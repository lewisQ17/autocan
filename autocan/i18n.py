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
import html
import json
import re
from pathlib import Path

from aiohttp import web

LANG_HEADER = "X-AutoCAN-Lang"
LANG_COOKIE = "autocan_lang"      # downloads and printed reports are opened by address, without the header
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


# ---------------------------------------------------------------- finished Dutch text (data files, reports) -> English
# Mirror of web/js/i18n-server.js: whole text, then a catalog entry with {placeholders} used as a pattern, then sentence by sentence.
_tpl: tuple[dict, dict[str, list], list] | None = None      # (catalog it was built from, by first 4 characters, the rest)
_SENTENCE = re.compile(r"(?<=[.!?])(\s+)(?=[A-ZÀ-Þ\d\"'(])")
_HTML_TEXT = re.compile(r">([^<>]+)<")
_HTML_SKIP = re.compile(r"(<(?:style|script)\b.*?</(?:style|script)>)", re.S | re.I)
_MD_LINE = re.compile(r"^(\s*(?:#+ |[-*] (?:\[[ x]\] )?|\d+\. |> )?)(.*?)(\s*)$")


def _templates() -> tuple[dict[str, list], list]:
    global _tpl
    cat = load_catalog()
    if _tpl is None or _tpl[0] is not cat:
        by: dict[str, list] = {}
        loose: list = []
        for nl, en in cat.items():
            if "{" not in nl or not en:
                continue
            letters = sum(c.isalpha() for c in _PLACEHOLDER.sub("", nl))
            first = nl.index("{")
            if letters < (6 if first >= 4 else 10):          # "{a} van {b}" would match anything
                continue
            rx, last, names = "", 0, []
            for m in _PLACEHOLDER.finditer(nl):
                rx += re.escape(nl[last:m.start()]) + "(.+?)"
                names.append(m.group(1))
                last = m.end()
            entry = (letters, re.compile(rx + re.escape(nl[last:]), re.S), names, en)
            (by.setdefault(nl[:4], []) if first >= 4 else loose).append(entry)
        for lst in (*by.values(), loose):
            lst.sort(key=lambda e: -e[0])
        _tpl = (cat, by, loose)
    return _tpl[1], _tpl[2]


def _via_template(s: str, depth: int) -> str | None:
    by, loose = _templates()
    for _, rx, names, en in (*by.get(s[:4], ()), *loose):
        m = rx.fullmatch(s)
        if not m:
            continue
        val: dict[str, str] = {}
        if any(val.setdefault(n, g) != g for n, g in zip(names, m.groups())):
            continue
        out = en if isinstance(en, str) else en[0 if val.get("n") == "1" else 1]
        return _fill(out, {k: (_look(v, depth + 1) if depth < 2 else v) for k, v in val.items()})
    return None


def _look(s: str, depth: int = 0) -> str:
    cat = load_catalog()
    e = cat.get(s)
    if isinstance(e, str) and e:
        return e
    if len(s) < 6:
        return s
    e = _via_template(s, depth)
    if e is not None:
        return e
    parts = _SENTENCE.split(s)
    if len(parts) > 1:
        return "".join(p if p.isspace() or not p else (cat[p] if isinstance(cat.get(p), str) and cat[p] else _via_template(p, depth) or p) for p in parts)
    return s


def tr_text(s: str) -> str:
    """A finished Dutch text in the language of this request; unknown text stays Dutch."""
    return _look(s) if _lang.get() == "en" and isinstance(s, str) and s and len(s) <= 4000 else s


def tr_html(doc: str) -> str:
    """The text between the tags of a report page (never attributes, styles or scripts)."""
    if _lang.get() != "en":
        return doc

    def one(m: re.Match) -> str:
        raw = m.group(1)
        core = raw.strip()
        if not core:
            return m.group(0)
        return ">" + raw.replace(core, html.escape(tr_text(html.unescape(core)), quote=False), 1) + "<"

    return "".join(p if i % 2 else _HTML_TEXT.sub(one, p) for i, p in enumerate(_HTML_SKIP.split(doc))).replace('lang="nl"', 'lang="en"', 1)


def tr_markdown(doc: str) -> str:
    if _lang.get() != "en":
        return doc
    return "\n".join(_MD_LINE.sub(lambda m: m.group(1) + tr_text(m.group(2)) + m.group(3), ln) if ln.strip() else ln for ln in doc.split("\n"))


@web.middleware
async def lang_mw(request: web.Request, handler):
    token = set_lang(request.headers.get(LANG_HEADER) or request.cookies.get(LANG_COOKIE))
    try:
        resp = await handler(request)
        if _lang.get() == "en" and request.path.startswith("/api/") and isinstance(resp, web.Response) and resp.status == 200:
            if resp.content_type == "text/html" and resp.text:
                resp.text = tr_html(resp.text)
            elif resp.content_type == "text/markdown" and resp.text:
                resp.text = tr_markdown(resp.text)
        return resp
    finally:
        reset_lang(token)
