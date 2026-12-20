"""Build-time tool: turns the English SAE J2012 generic DTC titles into Dutch titles (rule based).

Input : a JSON list of [code, english_title] pairs (extracted from the Wal33D/dtc-database `generic_codes` view, MIT).
Output: autocan/kb/data/dtc_generic.json  ->  {"P0300": ["Random/Multiple Cylinder Misfire Detected", "<dutch>"], ...}

Run:  python autocan/kb/data/build_dtc_nl.py generic.json [--report]
The translation is word/phrase based (see nl_glossary.py) and therefore marked as automatic in the app
(`DtcInfo.source`); the ~150 most common codes are overridden by hand-written Dutch in autocan/kb/dtc_curated.py.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from nl_glossary import FAULT_PHRASES, GLOSSARY, PHRASES  # noqa: E402

MAX_CHUNK = 28
_FAULT_KEYS = sorted(FAULT_PHRASES, key=lambda k: -len(k.split()))
_PHRASE_KEYS = sorted(PHRASES, key=lambda k: -len(k.split()))
_FRAMES = [
    (re.compile(r"^Invalid Data Received From (.+)$", re.I), "Ongeldige gegevens ontvangen van "),
    (re.compile(r"^Lost Communication With (.+)$", re.I), "Communicatie verloren met "),
    (re.compile(r"^Software Incompatibility With (.+)$", re.I), "Software niet compatibel met "),
]
_BANK = re.compile(r"\(?\bBank #?(\d)(?:\s+Sensor\s+(\d))?\)?", re.I)
_DESIG = re.compile(r"^(?:[A-Za-z]|[\d/\-]+|[A-Z]/[A-Z]|[A-Z]-[A-Z])$")
NO_COLON = {"gedetecteerd", "lek gedetecteerd", "geen activiteit gedetecteerd", "vervangen"}

unknown: dict[str, int] = {}


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:] if s else s


def _lookup(word: str) -> tuple[str, str]:
    """-> (dutch, kind) kind in N (glue) / S (standalone) / D (designator) / A (acronym, hyphen glue)."""
    w = word.strip().strip("“”\"")
    key = w.lower()
    if key not in GLOSSARY and "/" in key and not key.startswith("/") and not key.endswith("/"):
        parts = [_lookup(x) for x in w.split("/")]
        if all(k != "S" or t.lower() in GLOSSARY for t, k in parts):
            return "/".join(t for t, _ in parts), "A"
    if (_DESIG.match(w) and key not in GLOSSARY) or (len(w) == 1 and w.isalpha()) or w.isdigit():
        return w, "D"
    nl = GLOSSARY.get(key)
    if nl is None:
        # strip trailing punctuation and retry
        k2 = key.strip(".,;:()")
        nl = GLOSSARY.get(k2)
        if nl is None:
            unknown[key] = unknown.get(key, 0) + 1
            return w, "S"
    if nl == "-":
        return "", "X"
    if nl.startswith("~"):
        return nl[1:], "S"
    if nl == "":
        return "", "X"
    if (nl.isupper() and len(nl) > 1) or "/" in nl or " " in nl or "(" in nl:
        return nl, "A" if " " not in nl else "S"
    return nl, "N"


def _pieces(tokens: list[str]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    i = 0
    low = [t.lower() for t in tokens]
    while i < len(tokens):
        hit = False
        for n in (4, 3, 2):
            ph = " ".join(low[i:i + n])
            if len(low[i:i + n]) == n and ph in PHRASES:
                val = PHRASES[ph]
                kind = "A" if (val.isupper() or "/" in val) else ("S" if " " in val else "N")
                out.append((val, kind))
                i += n
                hit = True
                break
        if hit:
            continue
        if low[i] == "cylinder" and i + 1 < len(tokens) and tokens[i + 1].isdigit():
            out.append(("cilinder", "S"))
            i += 1
            continue
        txt, kind = _lookup(tokens[i])
        if kind != "X":
            out.append((txt, kind))
        i += 1
    return out


def _link(prev: str, kind_prev: str) -> str:
    """Dutch tussen-s: 'spanning' + 'sensor' -> 'spanningssensor'."""
    return "s" if prev.endswith("ing") and not prev.endswith(("iging",)) else ""


def _compose(pieces: list[tuple[str, str]]) -> str:
    words: list[str] = []
    cur = ""
    prev_kind = ""
    for txt, kind in pieces:
        if kind in ("N", "A"):
            if cur:
                if kind == "A" or prev_kind == "A":
                    cand = cur + "-" + txt
                else:
                    cand = cur + _link(cur, prev_kind) + txt
                # keep compounds readable: start a new hyphenated chunk when too long
                chunk = cand.rsplit("-", 1)[-1]
                if len(chunk) > MAX_CHUNK and "-" not in cand[len(cur):len(cur) + 1]:
                    cand = cur + "-" + txt
                cur = cand
            else:
                cur = txt
        else:
            if cur:
                words.append(cur)
                cur = ""
            words.append(txt)
        prev_kind = kind
    if cur:
        words.append(cur)
    return " ".join(w for w in words if w)


def _subject(text: str) -> str:
    text = text.strip()
    # parenthesised parts are translated on their own
    parts = re.split(r"(\([^)]*\))", text)
    out: list[str] = []
    for p in parts:
        if not p.strip():
            continue
        if p.startswith("(") and p.endswith(")"):
            inner = _subject(p[1:-1])
            out.append(inner if inner.startswith("(") else "(" + inner + ")")
        else:
            out.append(_compose(_pieces(p.replace("/ ", "/").split())))
    return " ".join(out)


def _peel_fault(tokens: list[str]) -> tuple[list[str], list[str]]:
    faults: list[str] = []
    for _ in range(3):
        low = [t.lower() for t in tokens]
        for key in _FAULT_KEYS:
            n = len(key.split())
            if len(low) > n and " ".join(low[-n:]) == key:
                tokens = tokens[:-n]
                faults.insert(0, FAULT_PHRASES[key])
                break
        else:
            break
        # "... Control" + circuit fault -> "aansturing"
        if tokens and tokens[-1].lower() == "control" and len(tokens) > 1:
            tokens = tokens[:-1]
            faults.insert(0, "aansturing")
        elif tokens and tokens[-1].lower() in ("sense", "sensing") and len(tokens) > 1:
            tokens = tokens[:-1]
            faults.insert(0, "meetcircuit")
        if faults and faults[-1] in ("circuit",):
            continue
        break
    return tokens, faults


def translate(en: str) -> str:
    en = en.strip().replace("  ", " ")
    en = re.sub(r"\bCircuit(?=Range)", "Circuit ", en)
    for rx, pre in _FRAMES:
        m = rx.match(en)
        if m:
            inner = m.group(1)
            bank, inner = _bank(inner)
            res = pre + _subject(inner)
            return _cap(res + bank)
    bank, en = _bank(en)
    tokens = en.replace("/ ", "/").split()
    tokens, faults = _peel_fault(tokens)
    subj = _subject(" ".join(tokens)) if tokens else ""
    if faults:
        # "aansturing" / "meetcircuit" are part of the subject, the rest is the fault
        head = [f for f in faults if f in ("aansturing", "meetcircuit")]
        rest = [f for f in faults if f not in head]
        if head:
            subj = (subj + " " + head[0]).strip()
        if rest:
            joined = ", ".join(rest)
            if joined == "circuit":
                subj = (subj + " circuit").strip() if not head else subj
            elif joined in NO_COLON:
                subj = f"{subj} {joined}".strip()
            else:
                subj = f"{subj}: {joined}" if subj else joined
    return _cap(subj + bank)


def _bank(text: str) -> tuple[str, str]:
    m = _BANK.search(text)
    if not m:
        return "", text
    bank, sens = m.group(1), m.group(2)
    rest = (text[:m.start()] + " " + text[m.end():]).strip()
    rest = re.sub(r"\s+", " ", rest)
    suffix = f" (bank {bank}" + (f", sensor {sens}" if sens else "") + ")"
    return suffix, rest


def is_generic_range(code: str) -> bool:
    """SAE J2012 ranges that are standardized (not manufacturer specific)."""
    sys_, d2, d3 = code[0], code[1], code[2]
    if sys_ == "P":
        return d2 in "02" or (d2 == "3" and d3 in "456789")
    return d2 in "03"


def main(argv: list[str]) -> int:
    src = Path(argv[1])
    rows = json.loads(src.read_text())
    out = {}
    skipped = 0
    for code, en in rows:
        if not is_generic_range(code):
            skipped += 1   # source flags a few manufacturer-range codes as generic; we do not ship those
            continue
        out[code] = [en, translate(en)]
    print(f"skipped {skipped} codes in manufacturer ranges")
    dest = Path(__file__).parent / "dtc_generic.json"
    dest.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":"), sort_keys=True))
    print(f"{len(out)} codes -> {dest} ({dest.stat().st_size // 1024} kB)")
    if "--report" in argv:
        print("unknown words:", len(unknown))
        print(sorted(unknown.items(), key=lambda kv: -kv[1])[:150])
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
