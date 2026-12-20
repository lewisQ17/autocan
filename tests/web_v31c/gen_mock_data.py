"""Writes the generated block of autocan/web/mock_v31_c.js from autocan.kb (the demo backend must serve exactly what the real route serves).

usage: python tests/web_v31c/gen_mock_data.py [--check]   (--check exits 1 when the file is out of date)
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MOCK = ROOT / "autocan" / "web" / "mock_v31_c.js"
BEGIN, END = "/* BEGIN GENERATED from autocan/kb (tests/web_v31c/gen_mock_data.py) */", "/* END GENERATED */"


def block() -> str:
    from autocan.kb.routes import payload
    return f"{BEGIN}\nexport const UNDERSTANDING = {json.dumps(payload(), ensure_ascii=False, indent=1)};\n{END}"


def current() -> str:
    text = MOCK.read_text(encoding="utf-8")
    m = re.search(re.escape(BEGIN) + r".*?" + re.escape(END), text, re.S)
    if not m:
        raise SystemExit("markers ontbreken in mock_v31_c.js")
    return text, m


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    text, m = current()
    new = text[:m.start()] + block() + text[m.end():]
    if "--check" in sys.argv:
        sys.exit(0 if new == text else 1)
    MOCK.write_text(new, encoding="utf-8")
