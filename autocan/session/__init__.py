"""Session layer: connection manager, scans, live polling, monitor, recorder/replay, DBCs, settings, safety.

`Session` is loaded when somebody asks for it: a small part such as `session.errors` then does not pull in the whole program, and every
module can be imported on its own."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .core import Session

__all__ = ["Session"]


def __getattr__(name: str) -> Any:
    if name == "Session":
        from .core import Session
        return Session
    raise AttributeError(name)
