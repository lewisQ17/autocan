"""json.loads that has one way to fail. A file with thousands of brackets raises RecursionError, which no `except ValueError` catches."""
from __future__ import annotations

import json
from typing import Any


def loads(text: str | bytes) -> Any:
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("te diep genest") from None
