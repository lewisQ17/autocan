"""Every Dutch text of this area has an English one. The checker of tests/i18n sees t() calls; these are the texts in data files."""
import json
import re
from pathlib import Path

from autocan.kb import model_facts, symptoms
from autocan.v9.knowledge import carbook, flows, inspection

I18N = Path(model_facts.__file__).resolve().parents[1] / "web" / "i18n"


def _catalog() -> dict:
    cat = json.loads((I18N / "glossary.json").read_text("utf-8"))
    for a in json.loads((I18N / "en" / "index.json").read_text("utf-8"))["areas"]:
        cat |= json.loads((I18N / "en" / f"{a}.json").read_text("utf-8"))
    return cat


def _texts(o, keys=()):
    if isinstance(o, dict):
        for k, v in o.items():
            if k.endswith("_nl") or k in keys:
                yield from (x for x in (v if isinstance(v, list) else [v]) if isinstance(x, str))
            if isinstance(v, (dict, list)):
                yield from _texts(v, keys)
    elif isinstance(o, list):
        for x in o:
            yield from _texts(x, keys)


def test_data_texts_have_english():
    cat = _catalog()
    want = set(symptoms.NL.values()) | set(_texts(carbook.adas())) | set(_texts(inspection.RULES)) | set(flows.ASK.values()) | {"Gemeten", "Niet gemeten", "geeft de auto niet"}
    for f in flows.load().values():
        want |= set(_texts(f, ("ask", "help", "text", "next")))
    for f in model_facts._files():
        parts = ("specs", "do", "intervals") + (("issues", "recalls", "codes") if f["make"] == "Alfa Romeo" else ())
        want |= set(_texts({k: f.get(k) for k in parts})) | {s["name"] for s in f["sources"].values()}
    for how, conds in inspection.HOW.values():
        want |= {how, *(c[3] for c in conds)}
    want |= {x for _i, label, example in carbook.FIELDS for x in (label, example)}
    missing = sorted(t for t in want if re.search(r"[A-Za-z]{4}", t) and t not in cat and not re.fullmatch(r"(DOT 4|G12\S*|EGR|5W-30 ACEA C3)", t))
    assert missing == []


def test_no_dash_as_punctuation():
    for f in flows.load().values():
        for x in _texts(f, ("ask", "help", "text", "next")):
            assert " - " not in x and "–" not in x and "—" not in x, x
