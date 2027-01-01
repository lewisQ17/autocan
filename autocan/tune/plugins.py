"""Method plug-ins: HOW a computer family is read and written over UDS (docs/V4.md T1, T4).

A method plug-in declares the families (and adapters) it is for and provides read/write (usually by subclassing
flash.UdsMethod and declaring memory layout, routine ids and a security key provider). This repository ships exactly
one: "sim", for the simulator's fake engine computer. Plug-ins for real computers are never shipped; a user may put
their own in <home>/tune/plugins/*.py, which AutoCAN only loads when the human-only setting `tune_user_plugins` is on
(default off). Every load is logged with the file's sha256. A user plug-in runs with AutoCAN's own rights: only
install code you trust.

User plug-in file contract: the module defines `PLUGINS = [obj, ...]` (or a single `PLUGIN = obj`), each obj with
    name: str, families: tuple[str, ...],
    declares(ident: EcuIdent, adapter_kind: str) -> bool,
    async read(uds, progress, *, enter=True, leave=True) -> bytes | None,
    async write(uds, data: bytes, progress) -> None,
    optional: image_size, read_regions, async reset(uds), security_key(seed, level) (the user's own key provider),
    signature_required: bool + sign(data) -> bytes (the user's own signer; the plug-in's write uses it).
A subclass of flash.UdsMethod can also declare named blocks, 28/85, a fingerprint, check parameters, keep-alive and its own packing
(see the docstring of UdsMethod). A plug-in with its own read/write gets blocks and resuming only when those methods take the
keywords `regions`, `resume` and `report`; without them it writes everything, as before.

v7 (docs/V7.md §4): such an owner plug-in may target a REAL computer family (e.g. the owner's MM10JA), human-only. The
flasher reports a computer that asks for a key or a signature the plug-in cannot give (flash.NEEDS_*), it never bypasses one.

Key files (docs/V5.md "Eigen leesmethode", v5.2): <home>/tune/plugins/keys/*.py, each defining
    security_key(seed: bytes, level: int) -> bytes
for the owner's own read-only method. They follow exactly the same trust path as method plug-ins (setting
`tune_user_plugins` on, file pinned by sha256 when the human switched it on, name "keys/<file>" in the pin) and are
loaded only when a read actually needs the key (load_key_file). AutoCAN itself ships no key file and no key algorithm.
"""
from __future__ import annotations

from ..i18n import t as _t
import hashlib
import logging
import os
import re
import stat
import sys
import types
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from .flash import FlashError, UdsMethod, blocks_of
from .model import EcuIdent

log = logging.getLogger("autocan.tune.plugins")

SETTING_KEY = "tune_user_plugins"      # human-only toggle, default False (wired by the integrator in settings)
PLUGIN_DIR = ("tune", "plugins")
KEY_DIR = "keys"                       # <home>/tune/plugins/keys/*.py: the owner's key files (pinned as "keys/<file>")
_KEY_NAME = re.compile(r"^[A-Za-z0-9_-]{1,64}\.py$")


class KeyFileError(FlashError):
    """A Dutch reason why an owner key file is not used."""


@runtime_checkable
class MethodPlugin(Protocol):
    name: str
    families: tuple[str, ...]

    def declares(self, ident: EcuIdent, adapter_kind: str) -> bool: ...

    async def read(self, uds: Any, progress: Any = None, *, enter: bool = True, leave: bool = True) -> bytes | None: ...

    async def write(self, uds: Any, data: bytes, progress: Any = None) -> None: ...


class SimMethod(UdsMethod):
    """Built-in plug-in for the simulator's fake engine computer (family "sim", autocan/sim/tune_ecu.py). It declares
    itself only for that family AND only on the simulator adapter, so its fake key never reaches a real computer."""

    name = "sim"
    families = ("sim",)
    source = "ingebouwd (simulator)"

    def __init__(self) -> None:
        from ..sim import tune_ecu as t
        self._t = t
        self.image_size = t.SIM_FLASH_SIZE
        self.memory_base = t.SIM_FLASH_BASE
        self.write_regions = ((0, t.SIM_FLASH_SIZE),)
        self.read_regions = ((0, t.SIM_FLASH_SIZE),)
        self.security_level = 0x01
        self.erase_routine = t.SIM_ROUTINE_ERASE
        self.check_routine = t.SIM_ROUTINE_CHECK
        self.alfid = t.SIM_ALFID
        self.fault_storage_off = True
        self.comm_control = (0x03, 0x01)
        self.keep_alive_s = 2.0

    @property
    def blocks(self) -> tuple[dict, ...]:
        names = {"kalibratie": _t("Kalibratie (tabellen en controlesom)"), "programma": _t("Programma")}
        return tuple({**b, "name": names[b["id"]]} for b in self._t.SIM_BLOCKS)

    def declares(self, ident: EcuIdent, adapter_kind: str) -> bool:
        return ident.family == "sim" and adapter_kind == "simulator"

    def security_key(self, seed: bytes, level: int) -> bytes:
        if level != 0x01:
            return super().security_key(seed, level)
        return self._t.sim_security_key(seed)


def builtin_plugins() -> list[Any]:
    return [SimMethod()]


def _valid(obj: Any) -> str | None:
    """None when obj looks like a method plug-in, else a Dutch reason."""
    name = getattr(obj, "name", None)
    if not isinstance(name, str) or not name.strip():
        return "geen naam"
    fams = getattr(obj, "families", None)
    if isinstance(fams, str) or not isinstance(fams, (list, tuple, set, frozenset)) or \
            not all(isinstance(f, str) and f for f in fams):
        return "geen geldige lijst families"
    for attr in ("declares", "read", "write"):
        if not callable(getattr(obj, attr, None)):
            return f"'{attr}' ontbreekt"
    return None


def plugin_dir(home: Path) -> Path:
    return Path(home).joinpath(*PLUGIN_DIR)


def _read_safe(path: Path) -> tuple[bytes | None, str | None]:
    """(bytes, None) of a plug-in file that is a plain file, not writable by others and owned by us; else (None, Dutch
    reason). The bytes are read once: what is hashed is what is executed."""
    try:
        st = path.lstat()
    except OSError as e:
        return None, f"Plug-in {path.name} is niet leesbaar ({e})."
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        return None, f"Plug-in {path.name} is geen gewoon bestand (bv. een snelkoppeling) en wordt niet geladen."
    if os.name != "nt" and st.st_mode & (stat.S_IWGRP | stat.S_IWOTH):       # Windows has no such bits and always reports them as set
        return None, f"Plug-in {path.name} is schrijfbaar voor anderen en wordt niet geladen."
    if hasattr(os, "getuid") and st.st_uid != os.getuid():
        return None, f"Plug-in {path.name} is niet van jouw gebruiker en wordt niet geladen."
    try:
        return path.read_bytes(), None
    except OSError as e:
        return None, f"Plug-in {path.name} is niet leesbaar ({e})."


def plugin_digests(home: Path) -> dict[str, str]:
    """{file name: sha256} of the regular, safely owned *.py files in the user plug-in folder. This is what the manager
    pins when the human switches user plug-ins on."""
    out: dict[str, str] = {}
    d = plugin_dir(home)
    if not d.is_dir():
        return out
    for path in sorted(d.glob("*.py")):
        data, _why = _read_safe(path)
        if data is not None:
            out[path.name] = hashlib.sha256(data).hexdigest()
    kd = d / KEY_DIR
    if kd.is_dir() and not kd.is_symlink():
        for path in sorted(kd.glob("*.py")):
            data, _why = _read_safe(path)
            if data is not None and _KEY_NAME.match(path.name):
                out[f"{KEY_DIR}/{path.name}"] = hashlib.sha256(data).hexdigest()
    return out


def valid_key_name(name: Any) -> bool:
    return isinstance(name, str) and bool(_KEY_NAME.match(name))


def load_key_file(home: Path, name: Any, *, enabled: Any, approved: dict[str, str] | None) -> Any:
    """The owner's `security_key(seed, level)` from <home>/tune/plugins/keys/<name>, or KeyFileError (Dutch).

    Same rule as a method plug-in: nothing runs unless the human switched eigen plug-ins on (`enabled is True`) and the
    exact bytes were pinned then (`approved["keys/<name>"]`). The bytes are read once; what is hashed is what runs. Seeds
    and keys are never logged here."""
    if not valid_key_name(name):
        raise KeyFileError(_t("Ongeldige naam voor een sleutelbestand (alleen letters, cijfers, - en _, eindigend op .py)."))
    if enabled is not True:
        raise KeyFileError(_t("Eigen plug-ins staan uit. Een sleutelbestand wordt alleen gebruikt als jij eigen plug-ins aanzet (Tunen > Plug-ins) en het bestand daarmee goedkeurt."))
    kd = plugin_dir(home) / KEY_DIR
    if kd.is_symlink():
        raise KeyFileError(_t("De map met sleutelbestanden is een snelkoppeling en wordt niet gebruikt."))
    path = kd / name
    data, why = _read_safe(path)
    if data is None:
        raise KeyFileError((why or f"Sleutelbestand {name} is niet leesbaar.").replace("Plug-in", "Sleutelbestand", 1))
    digest = hashlib.sha256(data).hexdigest()
    pin = f"{KEY_DIR}/{name}"
    if not isinstance(approved, dict) or approved.get(pin) != digest:
        log.warning("sleutelbestand %s geweigerd: sha256 %s is niet goedgekeurd", path, digest)
        raise KeyFileError(_t("Sleutelbestand {name} is nieuw of gewijzigd sinds je eigen plug-ins aanzette en wordt niet gebruikt. Controleer het bestand en zet eigen plug-ins opnieuw aan om het goed te keuren.", name=name))
    modname = f"autocan_user_tune_key_{path.stem}_{digest[:8]}"
    log.warning("sleutelbestand laden: %s (sha256 %s)", path, digest)
    mod = types.ModuleType(modname)
    mod.__file__ = str(path)
    try:
        exec(compile(data, str(path), "exec"), mod.__dict__)   # noqa: S102 - opt-in, human-approved, hash-pinned
    except Exception as e:  # noqa: BLE001 - a broken user file must not stop AutoCAN
        log.warning("sleutelbestand %s faalde bij laden (%s)", path, type(e).__name__)
        raise KeyFileError(_t("Sleutelbestand {name} kon niet geladen worden ({name__}).", name=name, name__=type(e).__name__)) from None
    fn = mod.__dict__.get("security_key")
    if not callable(fn):
        raise KeyFileError(_t("Sleutelbestand {name} definieert geen functie security_key(seed, level).", name=name))
    return fn


def load_user_plugins(home: Path, *, enabled: Any = False, approved: dict[str, str] | None = None
                      ) -> tuple[list[Any], list[str]]:
    """(plugins, Dutch warnings). Loads nothing unless `enabled is True` (the setting `tune_user_plugins`).

    `approved` pins what the human switched on: {file name: sha256}. A file that is not in it, or whose bytes no longer
    match, is NOT executed (it was added or swapped after approval). `None` skips the pin (direct library use only; the
    manager always passes it). The file is read once and that exact byte string is hashed, compiled and executed."""
    if enabled is not True:
        return [], []
    d = plugin_dir(home)
    if not d.is_dir():
        return [], []
    builtin_names = {p.name for p in builtin_plugins()}
    plugins: list[Any] = []
    warnings: list[str] = []
    for path in sorted(d.glob("*.py")):
        data, why = _read_safe(path)
        if data is None:
            warnings.append(why or f"Plug-in {path.name} is niet leesbaar.")
            continue
        digest = hashlib.sha256(data).hexdigest()
        if approved is not None and approved.get(path.name) != digest:
            warnings.append(f"Plug-in {path.name} is nieuw of gewijzigd sinds je eigen plug-ins aanzette en wordt niet "
                            "geladen. Controleer het bestand en zet eigen plug-ins opnieuw aan om het goed te keuren.")
            log.warning("gebruikers-plug-in %s geweigerd: sha256 %s is niet goedgekeurd", path, digest)
            continue
        modname = f"autocan_user_tune_plugin_{path.stem}_{digest[:8]}"
        log.warning("gebruikers-plug-in laden: %s (sha256 %s)", path, digest)
        try:
            mod = types.ModuleType(modname)
            mod.__file__ = str(path)
            sys.modules[modname] = mod
            exec(compile(data, str(path), "exec"), mod.__dict__)   # noqa: S102 - opt-in, human-approved, hash-pinned
        except Exception as e:  # noqa: BLE001 - a broken user file must not stop AutoCAN
            sys.modules.pop(modname, None)
            log.exception("gebruikers-plug-in %s faalde bij laden", path)
            warnings.append(f"Plug-in {path.name} kon niet geladen worden: {type(e).__name__}: {e}")
            continue
        found = getattr(mod, "PLUGINS", None)
        if found is None and getattr(mod, "PLUGIN", None) is not None:
            found = [mod.PLUGIN]
        if not isinstance(found, (list, tuple)) or not found:
            warnings.append(f"Plug-in {path.name} definieert geen PLUGINS.")
            continue
        for obj in found:
            why = _valid(obj)
            if why:
                warnings.append(f"Plug-in in {path.name} wordt geweigerd: {why}.")
                continue
            if obj.name in builtin_names or any(p.name == obj.name for p in plugins):
                warnings.append(f"Plug-in '{obj.name}' uit {path.name} gebruikt een naam die al bestaat en wordt niet geladen.")
                continue
            try:
                obj.source = f"gebruiker: {path.name} (sha256 {digest[:12]})"
            except (AttributeError, TypeError):
                pass
            plugins.append(obj)
    return plugins, warnings


class UserPluginCache:
    """Loads the user plug-ins once and only again when the folder's files change (name, size, mtime) or the approval
    changes. Without this every status poll would re-execute the user's code."""

    def __init__(self) -> None:
        self._key: tuple | None = None
        self._value: tuple[list[Any], list[str]] = ([], [])

    @staticmethod
    def _signature(home: Path) -> tuple:
        d = plugin_dir(home)
        if not d.is_dir():
            return ()
        sig = []
        for path in sorted(d.glob("*.py")):
            try:
                st = path.lstat()
            except OSError:
                continue
            sig.append((path.name, st.st_size, st.st_mtime_ns, st.st_mode, st.st_ino))
        return tuple(sig)

    def get(self, home: Path, *, enabled: Any, approved: dict[str, str] | None) -> tuple[list[Any], list[str]]:
        if enabled is not True:
            self.clear()
            return [], []
        key = (str(home), self._signature(home), tuple(sorted((approved or {}).items())), approved is None)
        if key != self._key:
            self._value = load_user_plugins(home, enabled=True, approved=approved)
            self._key = key
        return list(self._value[0]), list(self._value[1])

    def clear(self) -> None:
        self._key, self._value = None, ([], [])


def available(home: Path | None = None, *, user_enabled: Any = False, approved: dict[str, str] | None = None,
              cache: UserPluginCache | None = None) -> list[Any]:
    """Built-in plug-ins plus (only when enabled) the user's."""
    out = builtin_plugins()
    if home is not None:
        loaded = (cache.get(home, enabled=user_enabled, approved=approved) if cache is not None
                  else load_user_plugins(home, enabled=user_enabled, approved=approved))
        out += loaded[0]
    return out


def for_ident(ident: EcuIdent, adapter_kind: str, plugins: list[Any] | None = None) -> Any | None:
    """The first plug-in that declares this computer on this adapter, or None (then AutoCAN cannot write it).

    v7: an owner plug-in (loaded from <home>, pinned by sha256) is only considered for a family it lists in `families`; its
    own declares() cannot widen that (an approved plug-in for the MM10JA never drives another family)."""
    for p in plugins if plugins is not None else builtin_plugins():
        if not isinstance(p, SimMethod) and ident.family not in tuple(getattr(p, "families", ()) or ()):
            continue
        try:
            if p.declares(ident, adapter_kind) is True:
                return p
        except Exception:  # noqa: BLE001
            log.exception("plug-in %s: declares() faalde", getattr(p, "name", "?"))
    return None


def plugin_json(p: Any) -> dict:
    return {"name": getattr(p, "name", "?"), "families": list(getattr(p, "families", ())),
            "source": getattr(p, "source", "?"), "image_size": getattr(p, "image_size", None),
            "blocks": [{"id": b["id"], "name": b["name"], "bytes": sum(e - s for s, e in b["regions"])} for b in blocks_of(p)]}
