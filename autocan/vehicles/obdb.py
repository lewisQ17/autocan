"""The bundled OBDb data pack (CC-BY-SA-4.0, https://github.com/OBDb): lookup by make / model / model year.

Layout (built by tools/build_data.py): data/obdb/index.json lists makes and models; data/obdb/makes/<make>.json.gz holds
the signalsets of one make: `fallback` = the make repo (valid for every model of that make) and `models[<name>]` = one
model repo. Every signalset file is the original OBDb JSON (`default.json` or a `YYYY-YYYY.json` year override).

Year rule (OBDb `python/signalsets/loader.py`, https://github.com/OBDb/.schemas): among the files whose range contains the
model year, the narrowest wins; otherwise `default.json`. An unknown year therefore means `default.json`, and the profile says so.
"""
from __future__ import annotations

import gzip
import json
import logging
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("autocan.vehicles.obdb")

DATA = Path(__file__).resolve().parent / "data" / "obdb"
_ALIASES = {"vw": "volkswagen", "vauxhall": "vauxhallopel", "opel": "vauxhallopel", "mercedes": "mercedesbenz",
            "mercedesamg": "mercedesbenz", "landrover": "landrover", "rangerover": "landrover", "citroen": "citroen"}
_YEAR_FILE = re.compile(r"^(\d{4})-(\d{4})$")
# Words that make a manufacturer string a different product than the passenger-car make (trucks, motorcycles, Korean/Chinese JV
# badges): no make at all is better than the wrong make's signal sets.
_NOT_A_CAR_MAKE = frozenset({"trucks", "truck", "motorrad", "motorfiets", "motorfietsen", "motorcycle", "motorcycles", "motorbike",
                             "fuso", "samsung", "yueda", "gac", "changan", "dongfeng"})


def norm(text: Any) -> str:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


def _words(text: Any) -> list[str]:
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", s)


def _is_word_prefix(short: list[str], long: list[str]) -> bool:
    return bool(short) and len(short) <= len(long) and long[:len(short)] == short


def pick_file(names: list[str] | set[str], year: int | None) -> tuple[str | None, str]:
    """-> (file name without .json, note_nl). Narrowest matching year range, else default."""
    ranges = []
    for n in names:
        m = _YEAR_FILE.match(n)
        if m:
            ranges.append((int(m.group(1)), int(m.group(2)), n))
    if year is None:
        if "default" in names:
            return "default", ("Modeljaar onbekend: de standaardset is gebruikt." if ranges else "")
        return None, "Modeljaar onbekend en er is geen standaardset."
    hits = sorted((hi - lo, n) for lo, hi, n in ranges if lo <= year <= hi)
    if hits:
        return hits[0][1], f"Set voor modeljaar {year}: {hits[0][1]}."
    if "default" in names:
        return "default", ""
    return None, f"Geen set voor modeljaar {year}."


@dataclass(slots=True)
class Selected:
    layer: str                  # "obdb_model" | "obdb_make"
    repo: str
    file: str
    sset: dict
    note: str = ""
    blob: str = ""


@dataclass(slots=True)
class MakeInfo:
    key: str
    name: str
    models: list[str] = field(default_factory=list)
    empty_models: list[str] = field(default_factory=list)
    has_fallback: bool = False


class ObdbBundle:
    def __init__(self, root: Path | None = None):
        self.root = Path(root) if root else DATA
        self._index: dict | None = None
        self._cache: dict[str, dict] = {}
        self._lock = threading.Lock()

    # ---- index -----------------------------------------------------------------------------
    def index(self) -> dict:
        if self._index is None:
            try:
                self._index = json.loads((self.root / "index.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as e:
                log.error("OBDb-index niet leesbaar (%s): %s", self.root, e)
                self._index = {"makes": {}, "empty_models": {}, "empty_repos": [], "generic": None}
        return self._index

    @property
    def available(self) -> bool:
        return bool(self.index().get("makes"))

    def makes(self) -> list[MakeInfo]:
        idx = self.index()
        out: dict[str, MakeInfo] = {}
        for key, m in idx["makes"].items():
            out[key] = MakeInfo(key, m["name"], sorted(m["models"], key=str.lower), [], bool(m.get("fallback")))
        for key, e in idx.get("empty_models", {}).items():
            mi = out.setdefault(key, MakeInfo(key, e["name"]))
            mi.empty_models = sorted(x for x in e["models"] if x)
        return sorted(out.values(), key=lambda m: m.name.lower())

    def find_make(self, text: Any) -> str | None:
        """Make key for free text ('Alfa Romeo', 'Fiat (Brazilië)', 'Ford SUV (VS)', 'alfa'). None when unknown."""
        raw = re.sub(r"\([^)]*\)", " ", str(text or ""))
        t = norm(raw)
        if not t:
            return None
        keys = set(self.index()["makes"]) | set(self.index().get("empty_models", {}))
        if self._is_other_product(raw, keys):
            return None
        t = _ALIASES.get(t, t)
        if t in keys:
            return t
        best = max((k for k in keys if t.startswith(k) and len(k) >= 2), key=len, default=None)
        if best:
            return best
        for alias, target in _ALIASES.items():
            if t.startswith(alias) and target in keys:
                return target
        if len(t) >= 4:
            hits = [k for k in keys if k.startswith(t)]
            if len(hits) == 1:
                return hits[0]
        return None

    @staticmethod
    def _is_other_product(raw: str, keys: set[str]) -> bool:
        """Trucks, motorcycles, and badges of two makes together ('Dongfeng Yueda Kia', 'GAC Toyota'): not one car make."""
        for segment in raw.split("/"):                       # 'Chrysler / Jeep / Dodge' is a family list, not a joint venture
            words = re.findall(r"[a-z0-9]+", unicodedata.normalize("NFKD", segment).encode("ascii", "ignore").decode().lower())
            if any(w in _NOT_A_CAR_MAKE and not (w in ("truck", "trucks") and "ram" in words) for w in words):
                return True
            found: set[str] = set()
            i = 0
            while i < len(words):
                two = _ALIASES.get(words[i] + words[i + 1], words[i] + words[i + 1]) if i + 1 < len(words) else None
                one = _ALIASES.get(words[i], words[i])
                if two is not None and two in keys:
                    found.add(two)
                    i += 2
                    continue
                if one in keys:
                    found.add(one)
                i += 1
            if len(found) >= 2:
                return True
        return False

    def make_name(self, key: str) -> str:
        idx = self.index()
        if key == "vauxhallopel":                     # the folder of both badges; the same car is an Opel outside the United Kingdom
            return "Opel"
        if key in idx["makes"]:
            return idx["makes"][key]["name"]
        return idx.get("empty_models", {}).get(key, {}).get("name", key)

    def find_model(self, key: str, text: Any) -> tuple[str | None, bool]:
        """-> (model name, empty). `empty` = the model repo exists in OBDb but holds no signals yet."""
        t = norm(text)
        if not t:
            return None, False
        idx = self.index()
        models = list(idx["makes"].get(key, {}).get("models", {}))
        for m in models:
            if norm(m) == t:
                return m, False
        for m in idx.get("empty_models", {}).get(key, {}).get("models", []):
            if m and norm(m) == t:
                return m, True
        # A prefix counts only on whole words: 'Giulia Veloce' is a 'Giulia', but 'M340i' is not an 'M3' and 'X50' not an 'X5'.
        typed = _words(text)
        cands = [m for m in models if _is_word_prefix(_words(m), typed) or _is_word_prefix(typed, _words(m))]
        if len(cands) == 1 and len(norm(cands[0])) >= 2:
            return cands[0], False
        return None, False

    # ---- data ------------------------------------------------------------------------------
    def _load_make(self, key: str) -> dict | None:
        with self._lock:
            if key in self._cache:
                return self._cache[key]
            entry = self.index()["makes"].get(key)
            if not entry:
                return None
            try:
                with gzip.open(self.root / entry["file"], "rt", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError) as e:
                log.error("OBDb-bestand %s niet leesbaar: %s", entry["file"], e)
                return None
            if len(self._cache) >= 3:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = data
            return data

    def select(self, make_key: str | None, model: str | None, year: int | None) -> tuple[list[Selected], list[str]]:
        """Signalsets that apply to this car, most specific first, plus Dutch notes."""
        notes: list[str] = []
        if not make_key:
            return [], notes
        data = self._load_make(make_key)
        out: list[Selected] = []
        if data is None:
            return out, notes
        if model and model in data["models"]:
            e = data["models"][model]
            name, note = pick_file(set(e["sets"]), year)
            if name:
                out.append(Selected("obdb_model", e["repo"], name, e["sets"][name], note, e.get("blobs", {}).get(name, "")))
            if note:
                notes.append(note)
        fb = data.get("fallback")
        if fb:
            name, note = pick_file(set(fb["sets"]), year)
            if name:
                out.append(Selected("obdb_make", fb["repo"], name, fb["sets"][name], note, fb.get("blobs", {}).get(name, "")))
        return out, notes

    def generic_command_count(self) -> int:
        g = self.index().get("generic")
        return int(g["commands"]) if g else 0

    def stats(self) -> dict:
        idx = self.index()
        models = sum(len(m["models"]) for m in idx["makes"].values())
        sigs = sum(s["signals"] for m in idx["makes"].values() for s in
                   ([m["fallback"]] if m.get("fallback") else []) + list(m["models"].values()))
        return {"makes": len(idx["makes"]), "models": models, "signals": sigs, "empty_repos": len(idx.get("empty_repos", [])),
                "source": idx.get("source"), "license": idx.get("license"), "fetched": idx.get("fetched")}
