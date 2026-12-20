"""Server-side translation (docs/I18N.md). Same idea as web/js/i18n.js: the Dutch source text is the key, Dutch is the fallback.

    from ..i18n import t
    raise BadRequest(t("Geen module met sleutel {key}.", key=key))

The language of a request comes from the header X-AutoCAN-Lang (sent by the UI api layer); `lang_mw` stores it in a contextvar so
`t()` needs no request argument. Catalogs are the SAME files the browser loads: autocan/web/i18n/en/<area>.json, listed in index.json.
Data files (DTC explanations, recipes, kb JSON) get English through `pick()` (sibling field `<name>_en`) or `data_text()` (sidecar
files autocan/web/i18n/en/data/<dataset>.json = {id: {field: text}}).
"""
from __future__ import annotations

import contextvars
import json
import re
from pathlib import Path

from aiohttp import web

LANG_HEADER = "X-AutoCAN-Lang"
DEFAULT_LANG = "nl"
LANGS = ("nl", "en")
CATALOG_DIR = Path(__file__).resolve().parent / "web" / "i18n" / "en"

_lang: contextvars.ContextVar[str] = contextvars.ContextVar("autocan_lang", default=DEFAULT_LANG)
_catalog: dict | None = None
_data: dict[str, dict] = {}
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def norm_lang(value) -> str:
    """'en', 'en-GB', 'EN' -> 'en'; anything else (also None) -> 'nl'."""
    return "en" if isinstance(value, str) and value.strip().lower().startswith("en") else DEFAULT_LANG


def lang_from_header(value) -> str:
    return norm_lang(value)


def get_lang() -> str:
    return _lang.get()


def set_lang(value) -> contextvars.Token:
    """Set the language for the current context; returns the token for `reset_lang`."""
    return _lang.set(norm_lang(value))


def reset_lang(token: contextvars.Token) -> None:
    _lang.reset(token)


def load_catalog(force: bool = False) -> dict:
    """Merge every area file listed in index.json. Missing/broken files are skipped: the Dutch text then simply shows."""
    global _catalog
    if _catalog is not None and not force:
        return _catalog
    cat: dict = {}
    try:
        cat.update(json.loads((CATALOG_DIR.parent / "glossary.json").read_text("utf-8")))   # lowest priority
    except (OSError, ValueError):
        pass
    try:
        areas = json.loads((CATALOG_DIR / "index.json").read_text("utf-8")).get("areas", [])
    except (OSError, ValueError):
        areas = []
    for area in areas:
        try:
            cat.update(json.loads((CATALOG_DIR / f"{area}.json").read_text("utf-8")))
        except (OSError, ValueError):
            continue
    _catalog = cat
    return cat


def _fill(text: str, kw: dict) -> str:
    if not kw:
        return text
    return _PLACEHOLDER.sub(lambda m: str(kw[m.group(1)]) if kw.get(m.group(1)) is not None else m.group(0), text)


def t(text: str, **kw) -> str:
    """Translate one Dutch source text for the current request language; placeholders {name} are filled from kw."""
    if _lang.get() == "en":
        e = load_catalog().get(text)
        if isinstance(e, str) and e:
            return _fill(e, kw)
    return _fill(text, kw)


_t = t


def tn(one: str, many: str, n: int, **kw) -> str:
    """Plural: English entry under the `one` text is ["{n} fault code", "{n} fault codes"]."""
    kw = {"n": n, **kw}
    if _lang.get() == "en":
        e = load_catalog().get(one)
        if isinstance(e, list) and len(e) >= 2 and e[0] and e[1]:
            return _fill(e[0] if n == 1 else e[1], kw)
    return _fill(one if n == 1 else many, kw)


def pick(rec: dict, name: str):
    """Data record with sibling fields: pick(rec, 'explain') -> rec['explain_en'] in English (when present), else rec['explain_nl'], else rec['explain']."""
    if _lang.get() == "en" and rec.get(f"{name}_en"):
        return rec[f"{name}_en"]
    return rec.get(f"{name}_nl", rec.get(name))


def data_text(dataset: str, ident, field: str, default):
    """Sidecar translation: web/i18n/en/data/<dataset>.json = {id: {field: text}}. Falls back to `default` (the Dutch)."""
    if _lang.get() != "en":
        return default
    if dataset not in _data:
        try:
            _data[dataset] = json.loads((CATALOG_DIR / "data" / f"{dataset}.json").read_text("utf-8"))
        except (OSError, ValueError):
            _data[dataset] = {}
    return (_data[dataset].get(str(ident)) or {}).get(field) or default


@web.middleware
async def lang_mw(request: web.Request, handler):
    token = set_lang(request.headers.get(LANG_HEADER))
    try:
        return await handler(request)
    finally:
        reset_lang(token)
