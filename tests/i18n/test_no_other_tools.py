"""AutoCAN never sends its user to another diagnosis program: it does the job itself, or says it cannot yet and how it can learn.

Scans everything a user can read: recipe and knowledge data, Python strings (not docstrings or comments), the web app, the English
catalogs and the bundled scripts. Source links, the research notes field and web addresses may name a program."""
from __future__ import annotations

import ast
import json
import re
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "autocan"
NAMES = re.compile(r"multi-?ecu-?scan|alfa ?obd|forscan|\bvcds\b|(?<!stm32 )\bvcp\b|obd ?eleven|witech|techstream|xentry|vediamo|\bodis\b|\bista\b|"
                   r"autel|mbito|bimmercode|\bcarly\b|dts monaco|abrites|(?-i:\bMES\b)", re.I)
# the same advice without a name
PHRASES = re.compile(r"diagnoseprogramma nodig|met (een|elk) (ander )?diagnoseprogramma|(met )?(je|jouw) eigen (toestel|tool)\b|in je tool\b|"
                     r"(doe|volg) .{0,40}met een ander programma", re.I)
URL = re.compile(r"\S*\b[\w-]+\.(com|net|org|io|uk|app)\b\S*")
NOT_SHOWN = {"sources", "research", "id", "group", "autocan_key"}       # JSON keys the screens never show as text


ADAPTERS = {"carly", "Carly"}                                             # an adapter's own name, to recognise it on a port


def bad(text: str) -> bool:
    if text in ADAPTERS:
        return False
    text = URL.sub("", text)
    return bool(NAMES.search(text) or PHRASES.search(text))


def json_strings(node, key=""):
    if isinstance(node, dict):
        for k, v in node.items():
            if k not in NOT_SHOWN:
                yield from json_strings(k, key)
                yield from json_strings(v, k)
    elif isinstance(node, list):
        for v in node:
            yield from json_strings(v, key)
    elif isinstance(node, str):
        yield node


def python_strings(path: Path):
    tree = ast.parse(path.read_text("utf-8"))
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            yield n.value


def js_lines(path: Path):
    src = re.sub(r"/\*.*?\*/", "", path.read_text("utf-8"), flags=re.S)
    for line in src.split("\n"):
        line = re.sub(r"(^|\s)//.*$", "", line)
        yield re.sub(r"keywords: '[^']*'", "", line)                    # search words the user may type, never shown


def texts():
    for p in sorted(PKG.rglob("*.json")):
        if "vendor" not in p.parts and p.parent.name != "obdb":
            for s in json_strings(json.loads(p.read_text("utf-8"))):
                yield p, s
    for p in sorted(PKG.rglob("*.py")):
        for s in python_strings(p):
            yield p, s
    for p in sorted((PKG / "web").rglob("*.js")):
        if "vendor" not in p.parts:
            for s in js_lines(p):
                yield p, s
    for p in sorted(PKG.rglob("*.script")):
        yield p, p.read_text("utf-8")


def test_no_text_sends_the_user_to_another_program():
    found = sorted({f"{p.relative_to(PKG)}: {s.strip()[:140]}" for p, s in texts() if bad(s)})
    assert not found, f"{len(found)} teksten noemen een ander programma:\n" + "\n".join(found[:60])


def test_the_check_itself_catches_the_advice():
    for text in ("Dat doe je met AlfaOBD.", "In MES onder Dashboard", "Daarvoor heb je een diagnoseprogramma nodig",
                 "Neem het op met je eigen toestel", "VCDS of OBDeleven"):
        assert bad(text), text
    for text in ("Bron: https://alfaobd.com/", "AutoCAN kan dit nog niet.", "Plak een uitlezing van een ander programma"):
        assert not bad(text), text


def test_the_readme_does_not_send_anybody_to_another_program():
    root = PKG.parent
    for name in ("README.md", "README.nl.md"):
        # the one line about what is not bundled may name where that data would come from
        lines = [x for x in (root / name).read_text("utf-8").split("\n") if not x.startswith(("Not included", "Niet meegeleverd"))]
        found = [x.strip()[:140] for x in lines if re.search(r"extern(al)? program(ma)? (that|die|verander|change)|with an external program|alfaobd|multiecuscan", x, re.I)]
        assert not found, f"{name}: {found}"


def test_english_pages_name_the_english_buttons():
    root = PKG.parent
    for name in ("docs/CONTRIBUTIONS.md", "docs/en/START.md", "README.md"):
        text = (root / name).read_text("utf-8")
        for dutch in ("Deel wat werkt", "Hulp en instellingen", "Maak mijn GitHub-bericht", "Meer info", "Toch uitvoeren"):
            assert dutch not in text, f"{name}: {dutch}"
    for name in ("contribution.yml", "test-report.yml"):
        assert "Share what works" in (root / ".github/ISSUE_TEMPLATE" / name).read_text("utf-8"), name
