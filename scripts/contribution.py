#!/usr/bin/env python3
"""Put an approved contribution in community/. Run by .github/workflows/contribution.yml when a maintainer labels an issue "approved".

    python scripts/contribution.py --event event.json --report report.md

The issue text comes from the event itself, and a post that was edited after posting is refused, so what the maintainer read is what goes in.
Everything in it is UNTRUSTED: nothing is run, imported or installed, no path is built from it, and the report never repeats it as markup.
It is all or nothing: one item that is refused leaves community/ as it was. Taking the label off takes the counts out again.
Format: docs/CONTRIBUTIONS.md.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autocan.core.model import AdapterError  # noqa: E402
from autocan.service import catalog, community, contribute, knowledge, recipe_share as rs  # noqa: E402

LABEL = "approved"
COUNTED = ("result", "car", "lock")
HEADING = "### What AutoCAN learned / Wat AutoCAN leerde"        # the label in .github/ISSUE_TEMPLATE/contribution.yml
# The first thing in the issue, under exactly the heading of the form: what stands there is always visible. Anything after it is never read.
_FENCE = re.compile(re.escape(HEADING) + r"\n\n```json\n(.*?)\n```(?:\n|$)", re.S)


class Stop(Exception):
    """Why this contribution is refused, for the maintainer."""


def clean(value, one_line: bool = True) -> str:
    """Text from outside without terminal escapes, direction overrides or other invisible characters."""
    if not isinstance(value, str):
        return ""
    s = "".join(c for c in value if c in "\n\t" or not unicodedata.category(c).startswith("C"))
    return " ".join(s.split()) if one_line else s


def obj(v) -> dict:
    return v if isinstance(v, dict) else {}


def seq_of(v) -> list:
    return v if isinstance(v, list) else []


def write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "wb") as f:
        f.write(data)
    os.replace(tmp, path)


# ---- reading the issue --------------------------------------------------------------------------------------
def read_items(body) -> list[dict]:
    m = _FENCE.match(body.replace("\r\n", "\n")) if isinstance(body, str) else None
    try:
        raw = json.loads(m.group(1))
        d = contribute.unwrap(raw)
        if json.dumps(raw, indent=1) != m.group(1) or contribute.wrap(d) != raw:      # exactly as AutoCAN writes it: no key twice, no line wider than the page
            raise ValueError
        if d["autocan_contribution"] != contribute.SCHEMA or not isinstance(d["items"], list) or not d["items"]:
            raise ValueError
        contribute.check_visible(m.group(1))
        return [read_item(i) for i in d["items"]]
    except AdapterError as e:
        raise Stop(str(e)) from None
    except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
        raise Stop("Dit is geen ongewijzigde tekst uit AutoCAN in het eerste vak.") from None


def read_item(i: dict) -> dict:
    """The same rebuild from known fields as in the app. Anything that still looks personal refuses it."""
    data, rd = i["data"], community.Redactor([])
    if i["kind"] == "part":
        if not isinstance(data["text"], list):
            raise ValueError
        data = {**data, "text": "\n".join(data["text"])}
    try:
        data = contribute.clean_data(i["kind"], data, rd)
    except AdapterError as e:
        raise Stop(str(e)) from None
    car = {k: rd.text(str(obj(i.get("car")).get(k) or "")[:80]) for k in ("make", "model", "year")}
    if i["kind"] == "part" and data["text"].split("\n") != i["data"]["text"]:      # what goes in is, line by line, what was read
        raise Stop("De tekst van dit bestand staat er niet regel per regel in.")
    if rd.counts:
        raise Stop("Er staat iets in dat op een persoonlijk gegeven lijkt: " + ", ".join(sorted(rd.counts)) + ".")
    return {"kind": i["kind"], "car": car, "data": data}


# ---- recipes and building blocks ----------------------------------------------------------------------------
def published_ids(folder: Path) -> set[str]:
    out = set()
    for path in folder.rglob("*.autocan-recipes.json"):
        try:
            out.update(str(e["recipe"]["id"]) for e in json.loads(path.read_text("utf-8"))["recipes"])
        except (OSError, ValueError, KeyError, TypeError):
            raise Stop(f"Onleesbaar pakket in de gemeenschapsmap: {path.name}") from None
    return out


def checked(data: dict, taken: set[str]) -> tuple[dict, list[dict]]:
    """The same checks as an import in AutoCAN. Raises Stop with the reason."""
    try:
        pack = rs.parse_pack(obj(data.get("pack")))
        return pack, rs.check_pack(pack, taken_ids=taken)
    except Exception as e:  # noqa: BLE001 - hostile input: anything that goes wrong means "not approved"
        raise Stop(clean(str(e)) or type(e).__name__) from None


def hidden(v) -> bool:
    if isinstance(v, str):
        return clean(v, one_line=False) != v
    if isinstance(v, dict):
        return any(hidden(k) or hidden(x) for k, x in v.items())
    return isinstance(v, list) and any(map(hidden, v))


def builtin_ids() -> set[str]:
    return {str(r["id"]) for r in catalog.load_bundled()}


def slug(text: str) -> str:
    plain = unicodedata.normalize("NFKD", clean(text)).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:40].strip("-")


def approve_recipe(item: dict, community_dir: Path) -> str:
    folder = community_dir / "recipes"
    try:
        raw_index = (folder / "index.json").read_bytes()
        listed = community.parse_index(raw_index)
        index = json.loads(raw_index)
    except Exception as e:  # noqa: BLE001
        raise Stop(f"community/recipes/index.json is niet leesbaar: {e}") from None
    pack, good = checked(item["data"], builtin_ids() | published_ids(folder))
    if hidden([g["recipe"] for g in good]):
        raise Stop("het recept bevat verborgen tekens (stuurtekens of tekstrichting).")
    created = pack.get("created")
    out = {"format": rs.FORMAT, "schema": rs.PACK_SCHEMA,
           "author": "",                  # a name is never published from a contribution
           "created": created if isinstance(created, str) and re.fullmatch(r"[0-9TZ:-]{1,30}", created) else "",
           "recipes": [{"sha256": g["sha256"], "status": g["pack_status"] if g["pack_status"] in catalog.STATUSES else None,
                        "recipe": g["recipe"]} for g in good]}
    data = (json.dumps(out, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")
    checked({"pack": json.loads(data)}, builtin_ids())      # what gets written must pass too
    rel = f"{slug(item['car'].get('make')) or 'onbekend'}/{good[0]['id'].strip('_') or 'recept'}.autocan-recipes.json"
    index["packs"].append({"path": rel, "sha256": hashlib.sha256(data).hexdigest()})
    new_index = (json.dumps(index, indent=1) + "\n").encode("utf-8")
    # AutoCAN refuses a larger list as a whole, so never make one
    total = sum((folder / p["path"]).stat().st_size for p in listed if (folder / p["path"]).is_file()) + len(data)
    if (len(index["packs"]) > community.MAX_PACKS or len(data) > rs.MAX_PACK_BYTES or total > community.MAX_TOTAL_BYTES
            or len(new_index) > community.MAX_INDEX_BYTES):
        raise Stop("de gemeenschapslijst zou te vol worden voor AutoCAN (aantal of grootte).")
    target = folder / rel
    if target.exists():
        raise Stop(f"{rel} bestaat al.")
    community.parse_index(new_index)
    write(target, data, 0o644)
    write(folder / "index.json", new_index, 0o644)
    return f"community/recipes/{rel}"


def approve_part(item: dict, community_dir: Path) -> str:
    """The text goes in unchanged, after a person read it; AutoCAN checks it again when somebody imports it."""
    d, folder = item["data"], community_dir / "onderdelen"
    what, text = d.get("what"), d.get("text")
    if not isinstance(text, str) or hidden([text, d.get("name"), d.get("about")]) or contribute._KEY_RX.search(text):
        raise Stop("verborgen tekens of sleutelmateriaal in de tekst.")
    if community.redact(text)[1]:
        raise Stop("er staat nog iets in dat op een persoonlijk gegeven lijkt.")
    if knowledge.PART_EXT[what] == "json":
        try:
            json.loads(text)
        except (ValueError, RecursionError):
            raise Stop("dit is geen geldig JSON-bestand.") from None
    if what == "carfacts":
        from autocan.v9.knowledge.carbook import check_model
        try:
            text = json.dumps(check_model(json.loads(text)), ensure_ascii=False, indent=1) + "\n"
        except Exception as e:  # noqa: BLE001
            raise Stop(f"dit is geen goed modelbestand: {e}") from None
        if hidden([text]) or contribute._KEY_RX.search(text) or community.redact(text)[1]:        # again: the file could hide it behind \\u codes
            raise Stop("er staat nog iets in dat verborgen is of op een persoonlijk gegeven lijkt.")
    data = text.encode("utf-8")
    sha = hashlib.sha256(data).hexdigest()
    lijst = "meer.json" if what in knowledge.MORE else "index.json"
    make, model = (clean(item["car"].get(k))[:80] for k in ("make", "model"))
    rel = f"{what}/{slug(make) or 'algemeen'}-{sha[:16]}.{knowledge.PART_EXT[what]}"
    try:
        parts = knowledge.parse_parts((folder / lijst).read_bytes())
    except Exception as e:  # noqa: BLE001
        raise Stop(f"community/onderdelen/{lijst} is niet leesbaar: {e}") from None
    if any(p["path"] == rel for p in parts):
        raise Stop("Dit onderdeel staat er al in.")
    parts.append({"what": what, "name": clean(d.get("name"))[:80], "about": clean(d.get("about"))[:1000], "make": make, "model": model,
                  "path": rel, "sha256": sha})
    index = (json.dumps({"schema": 1, "parts": parts}, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    knowledge.parse_parts(index)
    if len(data) > knowledge.MAX_PART or len(index) > knowledge.MAX_PARTS_BYTES:
        raise Stop("dit onderdeel of de lijst wordt te groot voor AutoCAN.")
    write(folder / rel, data, 0o644)
    write(folder / lijst, index, 0o644)
    return f"community/onderdelen/{rel}"


# ---- knowledge per car --------------------------------------------------------------------------------------
def hexed(kind: str, value) -> str:
    """0X7e0 -> 0x7E0; what is not a clean number becomes empty."""
    s = clean(value).upper().replace("0X", "0x", 1)
    return s if knowledge.hex_ok(kind, s) else ""


def named(value) -> str:
    s = clean(value)
    return s if knowledge.name_ok(s) and not community.redact(s)[1] else ""


def build_cars(items: list[dict], known: set[str]) -> list[dict]:
    """Per make and model: numbers and counts of people. No contributor, no free text, no part number of one car."""
    cars: dict[tuple, dict] = {}
    for i in sorted(items, key=lambda i: i["seq"]):
        make, model = named(i["car"].get("make")), named(i["car"].get("model"))
        if not knowledge.key(make) or not knowledge.key(model):
            continue
        c = cars.setdefault((knowledge.key(make), knowledge.key(model)),
                            {"make": make, "model": model, "years": set(), "who": set(), "did": {}, "mods": {}, "last": {}, "locks": {}})
        who, d = i["contributor"], i["data"]
        if i["kind"] in ("result", "car", "lock"):
            c["who"].add(who)
            c["years"].update(re.findall(r"^\d{4}$", clean(i["car"].get("year"))))
        if i["kind"] == "result" and clean(d.get("outcome")) in knowledge.OUTCOMES and (clean(d.get("what")) in known or re.fullmatch(r"coding\.[0-9a-f]{4}", clean(d.get("what")))):
            c["last"][clean(d["what"]), who] = d["outcome"]                  # one person counts once: the latest outcome
        elif i["kind"] == "car":
            if hexed("settings_did", d.get("settings_did")):
                c["did"].setdefault(hexed("settings_did", d["settings_did"]), set()).add(who)
            for m in map(obj, seq_of(d.get("modules"))):
                if address := hexed("address", m.get("address")):
                    c["mods"].setdefault(address, {}).setdefault(named(m.get("name")), set()).add(who)
        elif i["kind"] == "lock":
            row = (named(d.get("module")), *(hexed(k, d.get(f)) for k, f in (("lock_address", "address"), ("service", "service"), ("id", "id"),
                                                                             ("level", "level"), ("nrc", "nrc"))))
            if any(row):
                c["locks"].setdefault(row, set()).add(who)
    out = []
    for _, c in sorted(cars.items()):
        if not c["who"]:
            continue
        functions: dict[str, dict] = {}
        for (what, _who), outcome in sorted(c["last"].items()):
            functions.setdefault(what, dict.fromkeys(knowledge.OUTCOMES, 0))[outcome] += 1
        out.append({
            "make": c["make"], "model": c["model"], "years": sorted(c["years"]), "people": len(c["who"]),
            "settings_did": max(sorted(c["did"]), key=lambda k: len(c["did"][k]), default=""),
            "modules": [{"name": max(sorted(n), key=lambda k: (bool(k), len(n[k]))), "address": a, "people": len(set().union(*n.values()))}
                        for a, n in sorted(c["mods"].items())][:knowledge.MAX_ROWS],
            "functions": [{"what": w, **n} for w, n in functions.items()][:knowledge.MAX_ROWS],
            "locks": [dict(zip(("module", "address", "service", "id", "level", "nrc"), row)) | {"people": len(w)}
                      for row, w in sorted(c["locks"].items(), key=lambda kv: (-len(kv[1]), kv[0]))][:knowledge.MAX_ROWS]})
    return out


def function_ids(community_dir: Path) -> set[str]:
    from autocan.functions.recipes import load_all
    return builtin_ids() | published_ids(community_dir / "recipes") | set(load_all()["items"])


def counted(item: dict) -> dict:
    """What stays in the repository: no part numbers and no wish."""
    d = dict(item["data"])
    d.pop("want", None)
    if item["kind"] == "car":
        d["modules"] = [{"name": m["name"], "address": m["address"]} for m in d["modules"]]
    return {**item, "data": d}


def write_knowledge(community_dir: Path) -> None:
    items = []
    for path in (community_dir / "bijdragen").glob("*.json"):
        d = json.loads(path.read_text("utf-8"))
        items += [{**i, "contributor": d["who"], "seq": (int(path.stem), n)} for n, i in enumerate(d["items"])]
    cars = build_cars(items, function_ids(community_dir))
    data = (json.dumps({"schema": 1, "cars": cars}, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    knowledge.parse_cars(data)
    if len(data) > knowledge.MAX_CARS_BYTES or len(cars) > knowledge.MAX_CARS:
        raise Stop("De kennis is te groot voor AutoCAN.")
    write(community_dir / "kennis" / "index.json", data, 0o644)


# ---- one event ----------------------------------------------------------------------------------------------
def approve(issue: dict, folder: Path) -> list[str]:
    items, done = read_items(issue.get("body")), []
    for i in items:
        if i["kind"] == "recipe":
            done.append(f"Recept toegevoegd: {approve_recipe(i, folder)}")
        elif i["kind"] == "part" and i["data"]["what"] in knowledge.PART_EXT:
            done.append(f"Bouwsteen toegevoegd: {approve_part(i, folder)}")
        elif i["kind"] not in COUNTED:
            done.append("Enkel om te lezen, niet toegevoegd: " + {"part": "code (een flashmethode)", "idea": "een idee"}.get(i["kind"], "een fout in AutoCAN"))
    numbers = [counted(i) for i in items if i["kind"] in COUNTED]
    if numbers:
        who = hashlib.sha256(str(int(issue["user"]["id"])).encode()).hexdigest()[:12]        # only to count one person once
        text = json.dumps({"who": who, "items": numbers}, indent=1) + "\n"
        write(folder / "bijdragen" / f"{int(issue['number'])}.json", text.encode("ascii"), 0o644)
        done.append(f"Meegeteld in de kennis per auto: {len(numbers)}")
    return done


def handle(event: dict, folder: Path, edited: str = "") -> list[str]:
    if obj(event.get("label")).get("name") != LABEL or event.get("action") not in ("labeled", "unlabeled"):
        return []
    if edited and event["action"] == "labeled":
        raise Stop("Dit bericht is na het plaatsen aangepast. Vraag om het opnieuw te plaatsen, dan is zeker wat je goedkeurt.")
    issue = obj(event.get("issue"))
    mine = Path("bijdragen") / f"{int(issue['number'])}.json"
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "community"
        shutil.copytree(folder, work)
        if event["action"] == "labeled":
            done = approve(issue, work)
        else:
            (work / mine).unlink(missing_ok=True)
            done = ["Niet meer meegeteld in de kennis per auto. Een recept of bouwsteen die er al in stond, haal je zelf weg."]
        write_knowledge(work)
        shutil.copytree(work, folder, dirs_exist_ok=True)
        if not (work / mine).exists():
            (folder / mine).unlink(missing_ok=True)
    return done


def plain(text: str) -> str:
    """For the answer under the issue: no mention, link or markup can come out of it."""
    return re.sub(r"[<>@`]", "", clean(text))[:300]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--event", type=Path, required=True, help="the event file of GitHub ($GITHUB_EVENT_PATH)")
    ap.add_argument("--report", type=Path, required=True, help="where the answer for under the issue goes")
    ap.add_argument("--edited", default="", help="when the issue text was edited after posting; empty = never")
    ap.add_argument("--community", type=Path, default=ROOT / "community", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    try:
        lines, code = handle(json.loads(args.event.read_text("utf-8")), args.community, args.edited), 0
    except Exception as e:  # noqa: BLE001 - hostile input: anything that goes wrong means "not approved"
        lines, code = ["Niet toegevoegd: " + (str(e) if isinstance(e, Stop) and str(e) else type(e).__name__)], 1
    report = "```text\n" + "\n".join(map(plain, lines)) + "\n```\n" if lines else ""
    args.report.write_text(report, "utf-8")
    print(report or "Niets te doen.")
    return code


if __name__ == "__main__":
    sys.exit(main())
