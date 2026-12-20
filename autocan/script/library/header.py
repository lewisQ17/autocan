"""Header comments of a `.script` file (docs/V3.md: `# beschrijving:` `# categorie:` `# vereist:`).

    # beschrijving: what the script does, in plain Dutch
    # categorie: motor_beschermen | accu | brandstof | onderhoud | rijstijl | track | opnames | comfort | diesel | elektrisch | merk
    # moeilijkheid: makkelijk | gemiddeld | gevorderd
    # vereist: motor:benzine, motor:diesel, motor:turbo, merk:alfa romeo, actie:spiegels_omlaag, <signaalnaam>
    # let-op: honest limits of this script (may be repeated)
    # bron: where a number or claim comes from (may be repeated)

Only the leading block of comment and blank lines is read (everything before the first line of code). Headers are plain
comments to the script language, so a script with or without them parses the same. Needs that can be derived from the
code (signals in conditions, `doe` actions) are NOT repeated in `vereist`: that line is only for what the code cannot say.
Unknown stays unknown: a missing category is "overig", a missing difficulty is "onbekend".
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

CATEGORIES: tuple[tuple[str, str], ...] = (
    ("motor_beschermen", "Motor beschermen"),
    ("accu", "Accu"),
    ("brandstof", "Brandstof"),
    ("onderhoud", "Onderhoud"),
    ("rijstijl", "Rijstijl"),
    ("track", "Circuit en sprint"),
    ("opnames", "Opnames"),
    ("comfort", "Comfort"),
    ("diesel", "Diesel"),
    ("elektrisch", "Elektrisch en hybride"),
    ("merk", "Per merk (alleen lezen)"),
)
OTHER_CATEGORY = ("overig", "Overig")
CATEGORY_IDS = frozenset(c for c, _ in CATEGORIES)
DIFFICULTIES = ("makkelijk", "gemiddeld", "gevorderd")
UNKNOWN_DIFFICULTY = "onbekend"

MAX_VALUE_CHARS = 700
MAX_NOTES = 8
MAX_HEADER_LINES = 60
MAX_REQUIREMENTS = 24

_LINE = re.compile(r"^\s*#\s*([A-Za-z][A-Za-z_\-]{1,20})\s*:\s*(.*?)\s*$")
_KEY_ALIASES = {"let-op": "let-op", "letop": "let-op", "let_op": "let-op", "waarschuwing": "let-op", "beschrijving": "beschrijving",
                "omschrijving": "beschrijving", "categorie": "categorie", "moeilijkheid": "moeilijkheid",
                "niveau": "moeilijkheid", "vereist": "vereist", "bron": "bron", "bronnen": "bron"}
_CATEGORY_ALIASES = {"motor": "motor_beschermen", "motorbescherming": "motor_beschermen", "motor_bescherming": "motor_beschermen",
                     "zuinig": "brandstof", "verbruik": "brandstof", "foutcodes": "onderhoud", "track_en_fun": "track",
                     "fun": "track", "opname": "opnames", "logboek": "opnames", "veiligheid": "rijstijl",
                     "hybride": "elektrisch", "ev": "elektrisch", "elektrisch_en_hybride": "elektrisch", "per_merk": "merk"}
_TOKEN = re.compile(r"^(?:(actie|merk|motor)\s*:\s*)?([A-Za-z0-9_. \-|]{1,64})$")
_ENGINE_KINDS = frozenset({"benzine", "diesel", "turbo"})


def clean_text(value: str, limit: int = MAX_VALUE_CHARS) -> str:
    """One line of printable text: control characters gone, runs of spaces folded, length limited."""
    value = re.sub(r"[\t\n\r\v\f]", " ", str(value))
    out = "".join(ch for ch in value if ch == " " or (ch.isprintable() and unicodedata.category(ch)[0] != "C"))
    return re.sub(r"\s+", " ", out).strip()[:limit]


def category_id(raw: str | None) -> str:
    key = re.sub(r"[\s\-]+", "_", clean_text(raw or "", 40).lower())
    if key in CATEGORY_IDS:
        return key
    return _CATEGORY_ALIASES.get(key, OTHER_CATEGORY[0])


def category_label(cid: str) -> str:
    return dict(CATEGORIES).get(cid, OTHER_CATEGORY[1])


@dataclass(frozen=True, slots=True)
class Requirement:
    """One entry of `# vereist:`: kind is "signaal", "actie", "merk" or "motor"."""
    kind: str
    value: str


@dataclass(frozen=True, slots=True)
class Header:
    beschrijving: str = ""
    categorie: str = OTHER_CATEGORY[0]
    moeilijkheid: str = UNKNOWN_DIFFICULTY
    vereist: tuple[Requirement, ...] = ()
    let_op: tuple[str, ...] = ()
    bron: tuple[str, ...] = ()
    problems: tuple[str, ...] = field(default=(), compare=False)    # Dutch notes about header lines that were ignored

    @property
    def present(self) -> bool:
        return bool(self.beschrijving or self.vereist or self.let_op or self.bron or self.categorie != OTHER_CATEGORY[0]
                    or self.moeilijkheid != UNKNOWN_DIFFICULTY)


def parse_requirements(value: str) -> tuple[tuple[Requirement, ...], list[str]]:
    reqs: list[Requirement] = []
    problems: list[str] = []
    for part in re.split(r"[,;]", value):
        part = clean_text(part, 80)
        if not part:
            continue
        m = _TOKEN.match(part)
        if not m:
            problems.append(f'Vereiste "{part[:40]}" is niet te lezen en is genegeerd.')
            continue
        kind, rest = m.group(1), m.group(2).strip()
        if kind == "actie":
            reqs.append(Requirement("actie", re.sub(r"\s+", "_", rest.lower())))
        elif kind == "merk":
            reqs.append(Requirement("merk", rest.lower()))
        elif kind == "motor":
            if rest.lower() not in _ENGINE_KINDS:
                problems.append(f'Motorsoort "{rest[:20]}" ken ik niet (kies benzine, diesel of turbo).')
                continue
            reqs.append(Requirement("motor", rest.lower()))
        else:
            reqs.append(Requirement("signaal", rest))
        if len(reqs) >= MAX_REQUIREMENTS:
            problems.append("Te veel vereisten; de rest is genegeerd.")
            break
    return tuple(reqs), problems


def parse_header(text: str) -> Header:
    """Header of a script text. Never raises; garbage in gives an empty Header."""
    if not isinstance(text, str):
        return Header()
    singles: dict[str, str] = {}
    notes: list[str] = []
    sources: list[str] = []
    problems: list[str] = []
    requirements: list[Requirement] = []
    for n, raw in enumerate(text.lstrip("﻿").replace("\r\n", "\n").replace("\r", "\n").split("\n")):
        if n >= MAX_HEADER_LINES:
            break
        stripped = raw.strip()
        if stripped and not stripped.startswith("#"):
            break                                   # the code starts: the header block is over
        m = _LINE.match(raw)
        if not m:
            continue
        key = _KEY_ALIASES.get(m.group(1).lower())
        if key is None:
            continue
        value = clean_text(m.group(2))
        if not value:
            continue
        if key == "let-op":
            if len(notes) < MAX_NOTES:
                notes.append(value)
        elif key == "bron":
            if len(sources) < MAX_NOTES:
                sources.append(value)
        elif key == "vereist":
            reqs, probs = parse_requirements(value)
            requirements.extend(reqs)
            problems.extend(probs)
        else:
            singles.setdefault(key, value)
    difficulty = singles.get("moeilijkheid", "").lower()
    if difficulty and difficulty not in DIFFICULTIES:
        problems.append(f'Moeilijkheid "{difficulty[:20]}" ken ik niet (kies makkelijk, gemiddeld of gevorderd).')
        difficulty = ""
    return Header(beschrijving=singles.get("beschrijving", ""), categorie=category_id(singles.get("categorie")),
                  moeilijkheid=difficulty or UNKNOWN_DIFFICULTY, vereist=tuple(requirements[:MAX_REQUIREMENTS]),
                  let_op=tuple(notes), bron=tuple(sources), problems=tuple(problems))
