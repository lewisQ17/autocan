"""What is publicly known about one model: recalls, known problems, fluids and sizes, small jobs without a tool, and the meaning of its own
fault codes (data/model_giorgio.json: Alfa Romeo Giulia and Stelvio, every item with its source), what only the dealer can do, and the list of
messages of the manufacturer to its workshops (data/bulletins_giorgio.json: numbers, dates, our own titles and the official address, never the document).

The facts come from handbooks, from messages of the manufacturer to the US government and from the recall registers; the texts are our own.
Rules: nothing is shown for another model; an item for one engine is left out when another engine is known, and keeps its `engines` label when
the engine is not known; a recall is never said to apply to this car, only the dealer can look that up by chassis number.
Public API: `for_car(make, model, year, engine)`, `about_code(code, make)`, `bulletins(make, model, year, engine, q)`, `engine_key(text)`.
"""
from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path

from .. import ownfiles

log = logging.getLogger("autocan.kb.model_facts")
DATA = Path(__file__).resolve().parent / "data"
ENGINE_NL = {"2.0": "2.0 benzine", "2.2": "2.2 diesel", "2.9": "2.9 V6"}
MAX_FOUND = 40                     # messages shown for one search; the count says how many there are


@lru_cache(maxsize=1)
def _bulletins() -> dict:
    """Not in the program itself: only there when the person has the list in the own folder (ownfiles)."""
    f = ownfiles.path(DATA / "bulletins_giorgio.json")
    if not f.is_file():
        return {"make": "", "titles": [], "items": [], "source": ""}
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        log.exception("berichtenlijst niet leesbaar")
        return {"make": "", "titles": [], "items": [], "source": ""}


@lru_cache(maxsize=1)
def _engine_codes() -> dict[str, str]:
    """Factory number or type code of an engine -> its key ("55273835" -> "2.0")."""
    return {code: eng for f in _files() for eng, codes in f.get("engine_codes", {}).items() for code in codes}


@lru_cache(maxsize=1)
def _files() -> tuple[dict, ...]:
    out = []
    for p in ownfiles.files(DATA, "model_*.json"):
        try:
            out.append(json.loads(p.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            log.exception("modelkennis %s niet leesbaar", p.name)
    return tuple(out)


def _same(a: str | None, b: str) -> bool:
    return bool(a) and re.sub(r"[^a-z0-9]", "", a.lower()).startswith(re.sub(r"[^a-z0-9]", "", b.lower()))


def engine_key(text: str | None) -> str | None:
    """"2.0 turbo" or a factory engine number -> "2.0"; None when the text names none, or more than one, of the three engines of this platform."""
    t = (text or "").lower().replace(",", ".")
    hits = {k for k, rx in (("2.0", r"\b2\.0|10\s?ja"), ("2.2", r"\b2\.[12]|diesel|jtd|edc\s?17"), ("2.9", r"\b2\.9|\bv6\b|quadrifoglio|med\s?17")) if re.search(rx, t)}
    plain = re.sub(r"[^a-z0-9]", "", t).upper()
    hits |= {eng for code, eng in _engine_codes().items() if code in plain}
    return hits.pop() if len(hits) == 1 else None


def _sources(f: dict, keys: list[str]) -> list[dict]:
    return [f["sources"][k] for k in keys if k in f["sources"]]


def source(key: str) -> dict | None:
    """{name, url} of one source of the files, for a screen that builds on the same handbook."""
    return next((f["sources"][key] for f in _files() if key in f["sources"]), None)


def for_car(make: str | None, model: str | None, year: int | None = None, engine: str | None = None) -> dict | None:
    """Everything that fits this car, or None when nothing is known for the model."""
    f = next((f for f in _files() if _same(make, f["make"]) and any(_same(model, m) for m in f["models"])), None)
    if f is None:
        return None
    name = next(m for m in f["models"] if _same(model, m))
    eng = engine_key(engine) if f["make"] == "Alfa Romeo" else None           # the keys are those of the Alfa Romeo: a "2.0" of another make is another engine

    def fits(i: dict) -> bool:
        y = i.get("years")
        # a model year starts in the autumn before it: one year of slack, because a European chassis number does not give it exactly
        return name in i["models"] and not (eng and i["engines"] and eng not in i["engines"]) and not (y and year and not y[0] - 1 <= year <= y[1] + 1)

    def out(i: dict) -> dict:
        d = {k: v for k, v in i.items() if k not in ("engines", "models", "sources")}
        # say for which engine or model an item is, unless that is already settled
        d["for_nl"] = [] if eng else [ENGINE_NL[e] for e in i["engines"]]
        if "sources" in i:
            d["sources"] = _sources(f, i["sources"])
        return d

    return {"make": f["make"], "model": name, "year": year, "engine": ENGINE_NL.get(eng or ""), "collected": f["collected"],
            **{k: [out(i) for i in f.get(k, []) if fits(i)] for k in ("issues", "recalls", "specs", "do", "dealer")},
            "bulletins": bulletins(make, name, year, engine)["total"]}


def _message(i: dict) -> dict:
    nl, en = _bulletins()["titles"][i["title"]]
    return {"id": i["id"], "number": i["no"], "date": i["date"], "title_nl": nl, "title_en": en, "years": i["years"], "models": i["models"], "codes": i["codes"],
            "for_nl": [ENGINE_NL[e] for e in i["engines"]], "url": i.get("url")}


def bulletins(make: str | None, model: str | None, year: int | None = None, engine: str | None = None, q: str = "") -> dict:
    """{total, items}: messages for this car that hold every word of `q` (a fault code, a number or a word of the title), newest first.
    `total` counts all that match, `items` holds the first MAX_FOUND; without `q` only the count is given."""
    d, eng, words = _bulletins(), engine_key(engine), q.lower().split()[:6]
    if not d["make"] or not _same(make, d["make"]):
        return {"total": 0, "items": []}

    def fits(i: dict) -> bool:
        return ((not model or any(_same(model, m) for m in i["models"])) and not (eng and i["engines"] and eng not in i["engines"])
                and not (year and i["years"] and not i["years"][0] - 1 <= year <= i["years"][1] + 1)
                and all(w in " ".join([*d["titles"][i["title"]], i["no"], *i["codes"]]).lower() for w in words))

    # the same message is sometimes filed twice
    hits = list({(i["no"], i["date"], i["title"], *i["codes"]) if i["no"] else i["id"]: i for i in d["items"] if fits(i)}.values())
    return {"total": len(hits), "items": [_message(i) for i in hits[:MAX_FOUND]] if words else []}


def _messages_about(code: str, make: str | None) -> list[dict]:
    """The messages that name a code, as one entry in the shape of a known problem."""
    d = _bulletins()
    hits = [i for i in d["items"] if code in i["codes"]] if d["make"] and _same(make, d["make"]) else []
    if not hits:
        return []
    titles = [d["titles"][n] for n in dict.fromkeys(i["title"] for i in hits)][:4]
    return [{"title_nl": "Berichten van de fabrikant aan garages", "title_en": "Messages of the manufacturer to garages",
             "what_nl": f"Deze code staat in {len(hits)} van die berichten. Ze gaan over: {'; '.join(nl for nl, _ in titles)}.",
             "what_en": f"This code is in {len(hits)} of those messages. They are about: {'; '.join(en for _, en in titles)}.",
             "check_nl": "Vraag de dealer of dit bij jouw auto al gedaan is. De berichten zijn voor Noord-Amerika geschreven.",
             "check_en": "Ask the dealer whether this has been done on your car. The messages were written for North America.",
             "years": None, "models": sorted({m for i in hits for m in i["models"]}), "for_nl": [],
             "sources": [{"name": f"{i['no'] or i['id']} ({i['date']})", "url": i.get("url") or d["source"]} for i in hits[:3]]}]


def about_code(code: str, make: str | None) -> dict | None:
    """{title_nl, title_en} (only when the files give this code a meaning) and the known problems that name it."""
    for f in _files():
        if not _same(make, f["make"]):
            continue
        named = f["codes"].get(code)
        issues = [{"title_nl": i["title_nl"], "what_nl": i["what_nl"], "check_nl": i["check_nl"], "years": i["years"], "models": i["models"],
                   "for_nl": [ENGINE_NL[e] for e in i["engines"]], "sources": _sources(f, i["sources"])} for i in f["issues"] if code in i["codes"]]
        issues += _messages_about(code, make)
        if named or issues:
            return {"title_nl": named["title_nl"] if named else None, "title_en": named["title_en"] if named else None, "issues": issues}
    return None
