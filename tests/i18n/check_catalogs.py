#!/usr/bin/env python3
"""Catalog checker (docs/I18N.md). Extracts every t('...') / tn('...', '...', n) literal from the JS under autocan/web and every
t(...) / _t(...) / tn(...) literal from the Python under autocan, and fails when the English catalog has no entry for it or when the
{placeholders} differ. Only files that import i18n are scanned. Non-literal calls (t(variable)) are ignored: keep such strings in a catalog by hand.

    .venv/bin/python tests/i18n/check_catalogs.py        # exit 0 = fine, 1 = problems (listed)
"""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "autocan"
I18N_DIR = PKG / "web" / "i18n"
PH = re.compile(r"\{(\w+)\}")
LIT = r"""('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*"|`(?:[^`\\]|\\.)*`)"""
JS_T = re.compile(r"(?<![\w.$])t\(\s*" + LIT)
JS_TN = re.compile(r"(?<![\w.$])tn\(\s*" + LIT + r"\s*,\s*" + LIT)
_ESC = {"n": "\n", "t": "\t", "\\": "\\", "'": "'", '"': '"', "`": "`"}


def js_unquote(lit: str) -> str | None:
    body = lit[1:-1]
    if lit[0] == "`" and "${" in body:
        return None
    return re.sub(r"\\(.)", lambda m: _ESC.get(m.group(1), m.group(1)), body)


def load_catalog() -> dict:
    cat: dict = {}
    gl = I18N_DIR / "glossary.json"
    if gl.exists():
        cat.update(json.loads(gl.read_text("utf-8")))
    areas = json.loads((I18N_DIR / "en" / "index.json").read_text("utf-8"))["areas"]
    for a in areas:
        cat.update(json.loads((I18N_DIR / "en" / f"{a}.json").read_text("utf-8")))
    return cat


def js_calls():
    for p in sorted((PKG / "web").rglob("*.js")):
        if "vendor" in p.parts or p.name in ("i18n.js", "i18n-hook.js"):
            continue
        s = p.read_text("utf-8")
        if "i18n.js" not in s:
            continue
        rel = p.relative_to(ROOT)
        for m in JS_TN.finditer(s):
            one, many = js_unquote(m.group(1)), js_unquote(m.group(2))
            if one is not None and many is not None:
                yield rel, one, many
        for m in JS_T.finditer(s):
            lit = js_unquote(m.group(1))
            if lit is not None:
                yield rel, lit, None


def py_calls():
    for p in sorted(PKG.rglob("*.py")):
        if p.name == "i18n.py" or "__pycache__" in p.parts:
            continue
        s = p.read_text("utf-8")
        if "i18n" not in s:
            continue
        try:
            tree = ast.parse(s)
        except SyntaxError:
            continue
        rel = p.relative_to(ROOT)
        for n in ast.walk(tree):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id == "i18n" else None)
            if name not in ("t", "_t", "tn") or not n.args:
                continue
            a = [x.value if isinstance(x, ast.Constant) and isinstance(x.value, str) else None for x in n.args[:2]]
            if name == "tn":
                if a[0] is not None and len(a) > 1 and a[1] is not None:
                    yield rel, a[0], a[1]
            elif a[0] is not None:
                yield rel, a[0], None


def check() -> list[str]:
    cat = load_catalog()
    errs: list[str] = []
    seen: set = set()
    for rel, one, many in [*js_calls(), *py_calls()]:
        if (one, many) in seen:
            continue
        seen.add((one, many))
        e = cat.get(one)
        if many is None:
            if not isinstance(e, str) or not e:
                errs.append(f"{rel}: geen Engelse vertaling voor {one!r}")
            elif set(PH.findall(e)) != set(PH.findall(one)):
                errs.append(f"{rel}: placeholders verschillen voor {one!r} -> {e!r}")
        else:
            want = [one, many]
            if not (isinstance(e, list) and len(e) == 2 and all(isinstance(x, str) and x for x in e)):
                errs.append(f"{rel}: meervoud {one!r} heeft een lijst [een, meer] nodig")
            else:
                for src, en in zip(want, e):
                    if set(PH.findall(en)) != set(PH.findall(src)):
                        errs.append(f"{rel}: placeholders verschillen voor {src!r} -> {en!r}")
    for k, v in cat.items():   # catalog entries themselves
        if isinstance(v, str) and set(PH.findall(v)) != set(PH.findall(k)):
            errs.append(f"catalogus: placeholders verschillen {k!r} -> {v!r}")
    return errs


def main() -> int:
    errs = check()
    for e in errs:
        print("FAIL", e)
    print(f"{len(errs)} problem(en)" if errs else "OK: alle t()/tn()-teksten hebben een Engelse vertaling")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
