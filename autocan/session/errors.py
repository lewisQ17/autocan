"""Session-level errors (all AdapterError subclasses so the server maps them the same way)."""
from __future__ import annotations

from ..core.model import AdapterError


class BadRequest(AdapterError):
    """Invalid input from the UI/API caller (HTTP 400, code bad_request)."""


class NotFound(AdapterError):
    """Unknown job, ECU, recording or DBC (HTTP 404, code bad_request)."""
