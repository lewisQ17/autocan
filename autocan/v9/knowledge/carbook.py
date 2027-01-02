"""What belongs to one car and is not read from it: the values the owner noted, the maintenance scheme of the maker, own model files, calibration ticks."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

from ...safejson import loads as safe_loads
from ...extras.common import JsonStore, text
from ...i18n import t as _t
from ...kb import model_facts
from ...session.durable import write_text_durable
from ...session.errors import BadRequest

log = logging.getLogger("autocan.v9.knowledge")
KB = Path(__file__).resolve().parents[2] / "kb" / "data"
# (id, Dutch label, example)
FIELDS = (("oil", "Motorolie, soort", "5W-30 ACEA C3"), ("oil_amount", "Motorolie, hoeveelheid", "4,5 liter met filter"), ("coolant", "Koelvloeistof", "G12evo, 50 procent"),
          ("brake_fluid", "Remvloeistof", "DOT 4"), ("gearbox_oil", "Olie van de versnellingsbak", "75W, 1,8 liter"), ("tyre_size", "Bandenmaat", "205/55 R16"),
          ("tyre_front", "Bandenspanning voor", "2,3 bar"), ("tyre_rear", "Bandenspanning achter", "2,1 bar"), ("wheel_torque", "Aanhaalmoment wielen", "120 Nm"),
          ("battery", "Accu", "70 Ah AGM"), ("bulbs", "Lampen", "dimlicht H7, grootlicht H1"), ("fuses", "Zekeringen", "F12 aansteker 15 A"), ("other", "Iets anders", ""))
IDS = [f[0] for f in FIELDS]
MAX_LEN, MAX_MODEL_FILE, MAX_MODEL_FILES = 200, 512 * 1024, 50
_ITEM = {"specs": ("group_nl", "label_nl", "value_nl"), "do": ("id", "title_nl", "steps_nl"), "intervals": ("title_nl",),
         "issues": ("id", "title_nl", "what_nl")}
KINDS = tuple(_ITEM)


@lru_cache(maxsize=1)
def adas() -> dict:
    return safe_loads((KB / "adas.json").read_text(encoding="utf-8"))


def check_model(d: Any) -> dict:
    try:
        return _check_model(d)
    except (TypeError, KeyError, AttributeError, IndexError):        # a part that is not what it should be, in a damaged or strange file
        raise BadRequest(_t("In het modelbestand staat een tekst die niet klopt.")) from None


def _check_model(d: Any) -> dict:
    """A shared model file in the format of kb/data/model_*.json. Only the known fields survive, with plain text and https sources."""
    if not isinstance(d, dict) or not isinstance(d.get("make"), str) or not isinstance(d.get("models"), list) or not isinstance(d.get("sources"), dict):
        raise BadRequest(_t("Dit is geen modelbestand: merk, modellen of bronnen ontbreken."))

    def line(v: Any, n: int = 300) -> str:
        if not isinstance(v, str) or not v.strip() or len(v) > n or re.search(r"[<>\x00-\x1f]", v):
            raise BadRequest(_t("In het modelbestand staat een tekst die niet klopt."))
        return v.strip()
    sources = {}
    for k, s in list(d["sources"].items())[:50]:
        url = s.get("url") or "" if isinstance(s, dict) else None
        if not isinstance(url, str) or (url and not url.startswith("https://")):
            raise BadRequest(_t("Elke bron in een modelbestand heeft een naam nodig, en een adres begint met https."))
        sources[line(k, 40)] = {"name": line(s.get("name")), "url": line(url, 500) if url else ""}
    models = [line(m, 60) for m in d["models"][:20]]
    out: dict[str, Any] = {"make": line(d["make"], 40), "models": models, "collected": line(d.get("collected") or "-", 20), "sources": sources}
    for kind, need in _ITEM.items():
        rows = []
        for i in (d.get(kind) or [])[:200]:
            if not isinstance(i, dict) or not set(i.get("sources") or ()) & set(sources):
                raise BadRequest(_t("Elk gegeven in een modelbestand heeft een bron nodig."))
            y = i.get("years")
            row = {k: [line(x) for x in i[k][:20]] if k == "steps_nl" and isinstance(i.get(k), list) else line(i.get(k)) for k in need}
            row |= {"models": [m for m in i.get("models") or models if m in models], "sources": [s for s in i["sources"] if s in sources],
                    "years": [int(y[0]), int(y[1])] if isinstance(y, list) and len(y) == 2 and all(type(v) is int for v in y) else None,
                    "engine_nl": line(i["engine_nl"], 80) if i.get("engine_nl") else "", "note_nl": line(i["note_nl"]) if i.get("note_nl") else "",
                    "fuel": i.get("fuel") if i.get("fuel") in ("benzine", "diesel") else "", "preset": i["preset"] if re.fullmatch(r"[a-z_]{2,30}", str(i.get("preset"))) else None}
            if kind != "do" and re.fullmatch(r"[0-9a-f]{10}", str(i.get("id"))):
                row["id"] = i["id"]
            if kind == "issues":
                row |= {"check_nl": line(i["check_nl"]) if i.get("check_nl") else "", "codes": [c for c in i.get("codes") or [] if re.fullmatch(r"[PCBU][0-9A-F]{4}", str(c))][:10]}
            row |= {k: i.get(k) if type(i.get(k)) is int and 0 < i[k] <= hi else None for k, hi in (("km", 1_000_000), ("months", 240))}
            if kind == "intervals" and not (row["km"] or row["months"]):
                raise BadRequest(_t("Een interval heeft kilometers of maanden nodig."))
            rows.append(row)
        out[kind] = rows
    return out


class CarBook:
    def __init__(self, home: Path):
        self.home = Path(home)
        self._notes = JsonStore(self.home / "autogegevens.json", dict)
        self._ticks = JsonStore(self.home / "rijhulplijst.json", dict)
        for s in (self._notes, self._ticks):
            if not isinstance(s.data, dict):
                s.data = {}

    # ---- own values ---------------------------------------------------------------------------------------------
    def notes(self, car_id: str) -> dict[str, str]:
        d = self._notes.data.get(car_id)
        return {k: v for k, v in d.items() if k in IDS} if isinstance(d, dict) else {}

    def lines(self, car_id: str) -> list[dict]:
        """[{label_nl, value}] for a car card or a job sheet: only what is filled in."""
        mine = self.notes(car_id)
        return [{"id": i, "label_nl": label, "value": mine[i]} for i, label, _e in FIELDS if mine.get(i)]

    def set_notes(self, car_id: str, body: dict) -> dict:
        unknown = set(body) - set(IDS)
        if unknown:
            raise BadRequest(_t("Dit gegeven kennen we niet."))
        new = {**self.notes(car_id), **{k: text(body[k], label, MAX_LEN) for k, label, _e in FIELDS if k in body}}
        self._notes.data[car_id] = {k: v for k, v in new.items() if v}
        self._notes.save()
        return self.notes(car_id)

    def forget(self, known: set[str]) -> None:
        for s in (self._notes, self._ticks):
            gone = [k for k in s.data if k not in known and k != "-"]
            for k in gone:
                del s.data[k]
            if gone:
                s.save()

    # ---- calibration ticks -----------------------------------------------------------------------------------------
    def ticks(self, car_id: str | None) -> list[str]:
        d = self._ticks.data.get(car_id or "-")
        return [x for x in d if isinstance(x, str)] if isinstance(d, list) else []

    def set_ticks(self, car_id: str | None, ids: Any) -> list[str]:
        known = {t["id"] for s in adas()["systems"] for t in s["tasks"]}
        if not isinstance(ids, list) or not set(map(str, ids)) <= known:
            raise BadRequest(_t("Deze lijst kennen we niet."))
        self._ticks.data[car_id or "-"] = [t["id"] for s in adas()["systems"] for t in s["tasks"] if t["id"] in ids]
        self._ticks.save()
        return self.ticks(car_id)

    def adas_lines(self, car_id: str | None) -> list[dict]:
        done = set(self.ticks(car_id))
        return [{"title_nl": s["title_nl"], "done": [t["text_nl"] for t in s["tasks"] if t["id"] in done], "open": [t["text_nl"] for t in s["tasks"] if t["id"] not in done]}
                for s in adas()["systems"] if any(t["id"] in done for t in s["tasks"])]

    # ---- model files -------------------------------------------------------------------------------------------------
    @property
    def _dir(self) -> Path:
        return self.home / "modelkennis"

    def _own(self) -> list[dict]:
        out = []
        for p in sorted(self._dir.glob("*.json"))[:MAX_MODEL_FILES] if self._dir.is_dir() else []:
            try:
                out.append({**check_model(safe_loads(p.read_text(encoding="utf-8"))), "file": p.name})
            except (OSError, ValueError, BadRequest) as e:
                log.warning("eigen modelbestand %s overgeslagen: %s", p.name, e)
        return out

    def add_fact(self, car: dict, body: Any) -> dict:
        """One thing the owner knows about this model, typed in the garage, into the person's own file of that model. `car` is a car of the garage."""
        if not isinstance(body, dict) or body.get("kind") not in KINDS:
            raise BadRequest(_t("Kies wat je wil toevoegen."))
        make, model = str(car.get("make") or "").strip(), str(car.get("model") or "").strip()
        if not make or not model:
            raise BadRequest(_t("Vul eerst het merk en het model van deze auto in."))
        kind, ident = body["kind"], uuid.uuid4().hex[:10]
        src = body.get("source") if isinstance(body.get("source"), str) else ""
        url = body.get("url") if isinstance(body.get("url"), str) else ""
        y0, y1 = body.get("from_year"), body.get("to_year")
        years = sorted([y0 or y1, y1 or y0]) if any(type(y) is int and 1950 <= y <= 2100 for y in (y0, y1)) else None
        item = {**{k: body.get(k) for k in ("label_nl", "value_nl", "title_nl", "what_nl", "check_nl", "note_nl", "km", "months", "codes") if body.get(k)},
                "id": ident, "group_nl": _t("Van eigenaars"), "models": [model], "years": years, "sources": [ident],
                "fuel": car.get("fuel") or ""}
        if kind == "do":
            item["steps_nl"] = [x.strip() for x in str(body.get("steps") or "").splitlines() if x.strip()]
            if not item["steps_nl"]:
                raise BadRequest(_t("Schrijf minstens één stap."))
        mine = next((f for f in self._own() if f["file"].startswith("eigen-") and model_facts._same(make, f["make"]) and f["models"] == [model]), None)
        d = {k: v for k, v in (mine or {"make": make, "models": [model], "sources": {}}).items() if k != "file"}
        d["collected"] = time.strftime("%Y-%m-%d")
        d["sources"] = {**d["sources"], ident: {"name": src.strip() or _t("een eigenaar"), "url": url.strip()}}
        d[kind] = [*(d.get(kind) or []), item]
        self._write_model(check_model(d), (mine or {}).get("file") or f"eigen-{uuid.uuid4().hex[:8]}.json")
        return {"id": ident}

    def drop_fact(self, ident: str) -> None:
        for f in self._own():
            name = f.pop("file")
            if name.startswith("eigen-") and any(i.get("id") == ident or ident in i["sources"] for k in KINDS for i in f[k]):
                for k in KINDS:
                    f[k] = [i for i in f[k] if ident not in i["sources"]]
                f["sources"].pop(ident, None)
                if any(f[k] for k in KINDS):
                    self._write_model(f, name)
                else:
                    (self._dir / name).unlink(missing_ok=True)
                return
        raise BadRequest(_t("Dit gegeven bestaat niet (meer)."))

    def own_files(self) -> list[dict]:
        """What the owner typed, per model: to share (service/contribute.py)."""
        return [{k: v for k, v in f.items() if k != "file"} for f in self._own() if f["file"].startswith("eigen-")]

    def _write_model(self, d: dict, name: str) -> None:
        if not (self._dir / name).exists() and len(list(self._dir.glob("*.json")) if self._dir.is_dir() else []) >= MAX_MODEL_FILES:
            raise BadRequest(_t("Er zijn al veel eigen modelbestanden. Verwijder er eerst een."))
        try:
            self._dir.mkdir(parents=True, exist_ok=True)
            write_text_durable(self._dir / name, json.dumps(d, ensure_ascii=False, indent=1))
        except OSError as e:
            raise BadRequest(_t("Bewaren mislukt: {fout}", fout=e.strerror or str(e))) from None

    def add_model(self, body: Any) -> dict:
        d = check_model(body)
        if len(list(self._dir.glob("*.json")) if self._dir.is_dir() else []) >= MAX_MODEL_FILES:
            raise BadRequest(_t("Er zijn al veel eigen modelbestanden. Verwijder er eerst een."))
        self._dir.mkdir(parents=True, exist_ok=True)
        name = re.sub(r"[^a-z0-9]+", "-", " ".join([d["make"], *d["models"]]).lower()).strip("-")[:50] or "model"
        if (self._dir / f"{name}.json").exists() and d not in [{k: v for k, v in f.items() if k != "file"} for f in self._own()]:
            name += "-" + hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:8]           # somebody else's file of the same model: keep both
        write_text_durable(self._dir / f"{name}.json", json.dumps(d, ensure_ascii=False, indent=1))
        return {"make": d["make"], "models": d["models"], "file": f"{name}.json"}

    def delete_model(self, name: str) -> None:
        if not re.fullmatch(r"[a-z0-9-]{1,60}\.json", name) or not (self._dir / name).is_file():
            raise BadRequest(_t("Dit modelbestand bestaat niet."))
        (self._dir / name).unlink()

    @staticmethod
    def _fits(f: dict, i: dict, model: str | None, year: int | None, fuel: str | None) -> bool:
        y = i.get("years")
        return (any(model_facts._same(model, m) for m in i["models"]) and not (y and year and not y[0] - 1 <= year <= y[1] + 1)
                and not (i.get("fuel") and fuel in ("benzine", "diesel") and i["fuel"] != fuel))

    def scheme(self, make: str | None, model: str | None, year: int | None, fuel: str | None) -> dict:
        """{intervals, specs, do}: intervals of the built-in files, and everything of the person's own files (the built-in rest is on the card already)."""
        out: dict[str, list] = {"intervals": [], "specs": [], "do": [], "issues": []}
        for own, f in [(False, f) for f in model_facts._files()] + [(True, f) for f in self._own()]:
            if not model_facts._same(make, f["make"]):
                continue
            for kind in out if own else ("intervals",):
                for i in f.get(kind) or []:
                    if self._fits(f, i, model, year, fuel):
                        out[kind].append({**i, "sources": [f["sources"][s] for s in i["sources"] if s in f["sources"]], "own": own, "typed": own and f["file"].startswith("eigen-")})
        return out

    def procedures(self, make: str | None = None) -> list[dict]:
        """Every job without a tool, the make of this car first."""
        rows = []
        for f in (*model_facts._files(), *self._own()):
            mine = model_facts._same(make, f["make"])
            rows += [{"make": f["make"], "mine": mine, "models": i["models"], "years": i.get("years"), "title_nl": i["title_nl"], "steps_nl": i["steps_nl"],
                      "note_nl": i.get("note_nl") or "", "sources": [f["sources"][s] for s in i["sources"] if s in f["sources"]]} for i in f.get("do") or []]
        return sorted(rows, key=lambda r: (not r["mine"], r["make"]))
