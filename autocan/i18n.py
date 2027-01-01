"""Server-side translation (docs/I18N.md). Same idea as web/js/i18n.js: the Dutch source text is the key, Dutch is the fallback.

    from ..i18n import t
    raise BadRequest(t("Geen module met sleutel {key}.", key=key))

The language of a request comes from the header X-AutoCAN-Lang (sent by the UI api layer); `lang_mw` stores it in a contextvar so
`t()` needs no request argument. Catalogs are the SAME files the browser loads: autocan/web/i18n/en/<area>.json, listed in index.json.
Every other folder autocan/web/i18n/<code>/ with an index.json is a language too; a text it lacks shows in English, then in Dutch.
Data files (DTC explanations, recipes, kb JSON) get English through `pick()` (sibling field `<name>_en`) or `data_text()` (sidecar
files autocan/web/i18n/en/data/<dataset>.json = {id: {field: text}}).
"""
from __future__ import annotations

import contextvars
import functools
import html
import json
import math
import re
from pathlib import Path

from aiohttp import web

LANG_HEADER = "X-AutoCAN-Lang"
LANG_COOKIE = "autocan_lang"      # downloads and printed reports are opened by address, without the header
DEFAULT_LANG = "nl"
LANGS = ("nl", "en")
CATALOG_DIR = Path(__file__).resolve().parent / "web" / "i18n" / "en"

_lang: contextvars.ContextVar[str] = contextvars.ContextVar("autocan_lang", default=DEFAULT_LANG)
_catalogs: dict[str, dict] = {}        # per language: its own texts over the English ones
_own: dict[str, dict] = {}             # only its own texts (they have their own plural rule)
_data: dict[str, dict] = {}
_CODE = re.compile(r"[a-z]{2,3}(-[a-z0-9]{2,8})?")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def _read(path: Path) -> dict:
    """A missing or broken file is an empty one: the text below it then simply shows."""
    try:
        d = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


@functools.cache
def languages() -> dict[str, dict]:
    """Every language folder: {code: {name, locale, machine}}. Dutch is the source text itself."""
    out = {"nl": {"name": "Nederlands", "locale": "nl-BE", "machine": False}, "en": {"name": "English", "locale": "en-GB", "machine": False}}
    for p in sorted(CATALOG_DIR.parent.glob("*/index.json")):
        code, idx = p.parent.name, _read(p)
        if code not in out and _CODE.fullmatch(code) and isinstance(idx.get("areas"), list):
            out[code] = {"name": str(idx.get("name") or code), "locale": str(idx.get("locale") or code), "machine": idx.get("machine") is True}
    return out


def norm_lang(value) -> str:
    """'en', 'en-GB', 'EN' -> 'en'; the code of another language folder -> that code; anything else (also None) -> 'nl'."""
    if not isinstance(value, str):
        return DEFAULT_LANG
    low = value.strip().lower()
    if low.startswith("en"):
        return "en"
    return next((x for x in (low, low.partition("-")[0]) if x in languages()), DEFAULT_LANG) if len(low) < 20 else DEFAULT_LANG


def lang_from_header(value) -> str:
    return norm_lang(value)


def get_lang() -> str:
    return _lang.get()


def set_lang(value) -> contextvars.Token:
    """Set the language for the current context; returns the token for `reset_lang`."""
    return _lang.set(norm_lang(value))


def reset_lang(token: contextvars.Token) -> None:
    _lang.reset(token)


def _folder(code: str) -> dict:
    d, cat = CATALOG_DIR.parent / code, {}
    for area in _read(d / "index.json").get("areas", []):
        cat.update(_read(d / f"{area}.json"))
    return cat


def own_catalog(code: str) -> dict:
    """The texts of one language, without the English below it."""
    if code not in _own:
        _own[code] = _folder(code) if code in languages() else {}
    return _own[code]


def load_catalog(lang: str | None = None) -> dict:
    """Glossary, then the English areas, then those of the language of this request: a later file wins."""
    code = lang or _lang.get()
    code = "en" if code == DEFAULT_LANG else code
    if code not in _catalogs:
        cat = {**_read(CATALOG_DIR.parent / "glossary.json"), **own_catalog("en")}
        _catalogs[code] = cat if code == "en" else {**cat, **own_catalog(code)}
    return _catalogs[code]


def coverage(code: str) -> dict:
    """What a translator still has to do: {total, done, percent, missing, wrong}; wrong = the {placeholders} or the shape of the entry differ."""
    want = load_catalog("en")
    have = want if code == "en" else own_catalog(code)
    missing, wrong = [], []
    for nl, en in want.items():
        e = have.get(nl)
        if not e:
            missing.append(nl)
            continue
        forms = e if isinstance(e, list) else list(e.values()) if isinstance(e, dict) else [e]
        holes = set(_PLACEHOLDER.findall(nl))
        # a plural form may leave {n} out ("one fault code"), but never invent a placeholder
        ok = all(isinstance(x, str) and x and set(_PLACEHOLDER.findall(x)) <= holes and holes - set(_PLACEHOLDER.findall(x)) <= ({"n"} if not isinstance(en, str) else set()) for x in forms)
        if not ok or isinstance(e, str) != isinstance(en, str) or (isinstance(e, list) and len(e) < 2) or (isinstance(e, dict) and "other" not in e):
            wrong.append(nl)
    done = len(want) - len(missing)
    return {"total": len(want), "done": done, "percent": math.floor(100 * done / len(want)) if want else 100, "missing": missing, "wrong": wrong}


# Which form a whole number takes, for languages whose rule is not "one, otherwise many" (Unicode CLDR; tests/v9_program checks it against the browser's own).
def _slavic(n: int) -> str:
    return "one" if n % 10 == 1 and n % 100 != 11 else "few" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "many"


_PLURAL = {
    "fr": lambda n: "one" if n < 2 else "other", "pt": lambda n: "one" if n < 2 else "other", "tr": lambda n: "one" if n == 1 else "other",
    "pl": lambda n: "one" if n == 1 else "few" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "many",
    "cs": lambda n: "one" if n == 1 else "few" if 2 <= n <= 4 else "other", "sk": lambda n: "one" if n == 1 else "few" if 2 <= n <= 4 else "other",
    "ru": _slavic, "uk": _slavic, "ro": lambda n: "one" if n == 1 else "few" if n == 0 or 1 <= n % 100 <= 19 else "other",
    **dict.fromkeys(("ja", "zh", "ko", "vi", "th", "id"), lambda n: "other"),
}


def _form(e, code: str, n) -> str | None:
    """The form of a plural entry for n: ["one", "many"], or {"one", "few", "many", "other"} for a language with more forms."""
    rule = _PLURAL.get(code.partition("-")[0])
    cat = rule(abs(n)) if rule and isinstance(n, int) else "one" if n == 1 else "other"
    if isinstance(e, list):
        return e[0 if cat == "one" else 1] if len(e) >= 2 and e[0] and e[1] else None
    return (e.get(cat) or e.get("other")) if isinstance(e, dict) else None


def _fill(text: str, kw: dict) -> str:
    if not kw:
        return text
    return _PLACEHOLDER.sub(lambda m: str(kw[m.group(1)]) if kw.get(m.group(1)) is not None else m.group(0), text)


def t(text: str, **kw) -> str:
    """Translate one Dutch source text for the current request language; placeholders {name} are filled from kw."""
    if _lang.get() != DEFAULT_LANG:
        e = load_catalog().get(text)
        if isinstance(e, str) and e:
            return _fill(e, kw)
    return _fill(text, kw)


_t = t


def tn(one: str, many: str, n: int, **kw) -> str:
    """Plural: English entry under the `one` text is ["{n} fault code", "{n} fault codes"]."""
    kw = {"n": n, **kw}
    if (code := _lang.get()) != DEFAULT_LANG:
        e = (own_catalog(code).get(one) and _form(own_catalog(code)[one], code, n)) or _form(load_catalog("en").get(one), "en", n)
        if e:
            return _fill(e, kw)
    return _fill(one if n == 1 else many, kw)


def pick(rec: dict, name: str):
    """Data record with sibling fields: pick(rec, 'explain') -> rec['explain_en'] in English (when present), else rec['explain_nl'], else rec['explain']."""
    if (code := _lang.get()) != DEFAULT_LANG and (e := rec.get(f"{name}_{code}") or rec.get(f"{name}_en")):
        return e
    return rec.get(f"{name}_nl", rec.get(name))


def data_text(dataset: str, ident, field: str, default):
    """Sidecar translation: web/i18n/en/data/<dataset>.json = {id: {field: text}}. Falls back to `default` (the Dutch)."""
    if (code := _lang.get()) == DEFAULT_LANG:
        return default
    for c in dict.fromkeys((code, "en")):
        key = f"{c}/{dataset}"
        if key not in _data:
            _data[key] = _read(CATALOG_DIR.parent / c / "data" / f"{dataset}.json")
        if e := (_data[key].get(str(ident)) or {}).get(field):
            return e
    return default


# ---------------------------------------------------------------- finished Dutch text (data files, reports) -> English
# Mirror of web/js/i18n-server.js: whole text, then a catalog entry with {placeholders} used as a pattern, then sentence by sentence.
_tpl: dict[str, tuple[dict[str, list], list]] = {}      # per language: (by first 4 characters, the rest)
_SENTENCE = re.compile(r"(?<=[.!?])(\s+)(?=[A-ZÀ-Þ\d\"'(])")
_HTML_TEXT = re.compile(r">([^<>]+)<")
_HTML_SKIP = re.compile(r"(<(?:style|script)\b.*?</(?:style|script)>)", re.S | re.I)
_MD_LINE = re.compile(r"^(\s*(?:#+ |[-*] (?:\[[ x]\] )?|\d+\. |> )?)(.*?)(\s*)$")


def _templates() -> tuple[dict[str, list], list]:
    code = _lang.get()
    if code not in _tpl:
        cat = load_catalog()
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
        _tpl[code] = (by, loose)
    return _tpl[code]


def _via_template(s: str, depth: int) -> str | None:
    by, loose = _templates()
    for _, rx, names, en in (*by.get(s[:4], ()), *loose):
        m = rx.fullmatch(s)
        if not m:
            continue
        val: dict[str, str] = {}
        if any(val.setdefault(n, g) != g for n, g in zip(names, m.groups())):
            continue
        num = val.get("n", "")
        out = en if isinstance(en, str) else _form(en, _lang.get() if isinstance(en, dict) else "en", int(num) if num.isdecimal() else num)
        if not out:
            continue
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
    return _look(s) if _lang.get() != DEFAULT_LANG and isinstance(s, str) and s and len(s) <= 4000 else s


def tr_html(doc: str) -> str:
    """The text between the tags of a report page (never attributes, styles or scripts)."""
    if _lang.get() == DEFAULT_LANG:
        return doc

    def one(m: re.Match) -> str:
        raw = m.group(1)
        core = raw.strip()
        if not core:
            return m.group(0)
        return ">" + raw.replace(core, html.escape(tr_text(html.unescape(core)), quote=False), 1) + "<"

    return "".join(p if i % 2 else _HTML_TEXT.sub(one, p) for i, p in enumerate(_HTML_SKIP.split(doc))).replace('lang="nl"', f'lang="{_lang.get()}"', 1)


def tr_markdown(doc: str) -> str:
    if _lang.get() == DEFAULT_LANG:
        return doc
    return "\n".join(_MD_LINE.sub(lambda m: m.group(1) + tr_text(m.group(2)) + m.group(3), ln) if ln.strip() else ln for ln in doc.split("\n"))


@web.middleware
async def lang_mw(request: web.Request, handler):
    token = set_lang(request.headers.get(LANG_HEADER) or request.cookies.get(LANG_COOKIE))
    try:
        resp = await handler(request)
        if _lang.get() != DEFAULT_LANG and request.path.startswith("/api/") and isinstance(resp, web.Response) and resp.status == 200:
            if resp.content_type == "text/html" and resp.text:
                resp.text = tr_html(resp.text)
            elif resp.content_type == "text/markdown" and resp.text:
                resp.text = tr_markdown(resp.text)
        return resp
    finally:
        reset_lang(token)
