"""Fakes for the script library tests. All data is fabricated; nothing here touches a car."""
from __future__ import annotations

import io
import zipfile

from autocan.script import ActionPort, ScriptEngine
from autocan.script.library import Context, LibraryManager
from autocan.script.library.compat import analyze
from autocan.script.library.catalog import Library
from autocan.script.store import ScriptStore
from autocan.session.signals import SignalBus


class _Guard:
    estop = False

    def check_action_send(self, action):
        return None


def make_engine(directory=None) -> ScriptEngine:
    port = ActionPort(lookup=lambda n: None, send=lambda a: None, names=lambda: [])
    return ScriptEngine(SignalBus(), port, lambda *a: None, lambda *a: None, _Guard(), store=ScriptStore(directory))


def make_manager(ctx: Context | None = None, directory=None) -> tuple[LibraryManager, ScriptEngine]:
    engine = make_engine(directory)
    return LibraryManager(engine, (lambda: ctx) if ctx is not None else None), engine


def full_context(lib: Library | None = None, **over) -> Context:
    """A context in which every bundled script has everything it needs: all its signals seen, all actions tested,
    a petrol turbo Alfa Romeo."""
    lib = lib or Library()
    seen: set[str] = set()
    actions: dict[str, str] = {}
    from autocan.script.names import canonical
    for s in lib.all():
        for name in s.needs.signals:
            seen.add(canonical(name))
        for a in s.needs.actions:
            actions[a] = "klaar"
        for r in s.header.vereist:
            if r.kind == "actie":
                actions[r.value] = "klaar"
    base = dict(seen=frozenset(seen), supported=None, actions=actions, connected=True,
                profile={"make": "Alfa Romeo", "model": "Giulia", "year": 2018, "engine": "2.0 turbo benzine"})
    base.update(over)
    return Context(**base)


def zip_bytes(entries: dict[str, bytes | str], symlink: str | None = None, raw_names: dict[str, bytes] | None = None) -> bytes:
    """A zip with exactly the entry names given (no normalisation, so `../x` stays `../x`)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in entries.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            if symlink is not None and name == symlink:
                info.external_attr = (0o120777 << 16)
            zf.writestr(info, data if isinstance(data, bytes) else data.encode("utf-8"))
    return buf.getvalue()


SIMPLE = 'script "{name}"\n\nals snelheid > 130 gedurende 5s\n  melding "Snel"\n'


def refuted_on_the_test_car(s) -> bool:
    """True for a script meant for another make or for a diesel: on full_context's petrol Alfa Romeo it is honestly "nee"."""
    return any((r.kind == "merk" and "alfa" not in r.value) or (r.kind == "motor" and r.value == "diesel") for r in s.header.vereist)
