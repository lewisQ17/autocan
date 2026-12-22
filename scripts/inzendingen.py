#!/usr/bin/env python3
"""The maintainer's inbox for contributions ("Help mee"), run on their own computer. There is deliberately no admin page online.

    python scripts/inzendingen.py bijwerken                            # the usual one: ophalen --alles + kennis + overzicht
    python scripts/inzendingen.py ophalen                              # pull what is new (--adres or AUTOCAN_CONTRIB_URL: elsewhere)
    python scripts/inzendingen.py ophalen --alles                      # start over, so deleted items disappear here too
    python scripts/inzendingen.py overzicht                            # one local HTML page
    python scripts/inzendingen.py bewaar <item-id>                     # one part as a plain text file, to read
    python scripts/inzendingen.py goedkeuren <item-id>                 # a recipe or part into community/ (never commits)
    python scripts/inzendingen.py kennis                               # what works per car into community/kennis (never commits)

The export token comes from AUTOCAN_EXPORT_TOKEN, or is printed by the command in AUTOCAN_EXPORT_TOKEN_CMD (a keychain).
Everything received is UNTRUSTED: nothing is run, imported or installed, no path is built from it, output is escaped.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import html
import json
import os
import re
import shlex
import subprocess
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from autocan.service import catalog, community, contribute, knowledge, recipe_share as rs  # noqa: E402

MAX_PAGE = 32 * 1024 * 1024
KEEP_MONTHS = 24
SHOWN_TEXT = 20000
LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")
_ID = re.compile(r"^[0-9a-f]{32}$")


class Stop(Exception):
    """A message for the maintainer; never holds the token."""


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


def valid(item) -> bool:
    return (isinstance(item, dict) and type(item.get("seq")) is int and item["seq"] > 0
            and isinstance(item.get("id"), str) and _ID.match(item["id"]) is not None
            and all(isinstance(item.get(k), str) for k in ("kind", "contributor", "received"))
            and isinstance(item.get("data"), dict) and isinstance(item.get("car"), dict))


# ---- local store --------------------------------------------------------------------------------------------
def load(folder: Path) -> dict[int, dict]:
    out = {}
    path = folder / "inzendingen.jsonl"
    for line in path.read_text("utf-8").split("\n") if path.exists() else []:
        try:
            item = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if valid(item):
            out[item["seq"]] = item
    return out


def write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode), "wb") as f:
        f.write(data)
    os.replace(tmp, path)


def save(folder: Path, items: dict[int, dict]) -> None:
    now = time.gmtime()
    cutoff = f"{now.tm_year - KEEP_MONTHS // 12:04d}" + time.strftime("-%m-%dT%H:%M:%S", now)
    lines = (json.dumps(items[k]) + "\n" for k in sorted(items) if items[k]["received"] >= cutoff)
    write(folder / "inzendingen.jsonl", "".join(lines).encode("ascii"))


def find(folder: Path, item_id: str, *kinds: str) -> dict:
    if not _ID.match(item_id):
        raise Stop("Een item-id is 32 tekens 0-9 en a-f.")
    for item in load(folder).values():
        if item["id"] == item_id and item["kind"] in kinds:
            return item
    raise Stop(f"Geen inzending van soort {' of '.join(kinds)} met dit id. Eerst 'ophalen'?")


# ---- ophalen ------------------------------------------------------------------------------------------------
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):        # the token must never travel to another address
        return None


def token() -> str:
    value = os.environ.get("AUTOCAN_EXPORT_TOKEN", "")
    command = os.environ.get("AUTOCAN_EXPORT_TOKEN_CMD", "")
    if not value and command:
        try:
            value = subprocess.run(shlex.split(command), capture_output=True, text=True, timeout=60, check=True).stdout
        except (OSError, ValueError, subprocess.SubprocessError):
            raise Stop("Het commando in AUTOCAN_EXPORT_TOKEN_CMD is mislukt.") from None
    value = value.strip()
    if not re.fullmatch(r"[!-~]+", value):
        raise Stop("Geen bruikbaar token: zet AUTOCAN_EXPORT_TOKEN of AUTOCAN_EXPORT_TOKEN_CMD.")
    return value


def cmd_ophalen(args) -> None:
    base = (args.adres or os.environ.get("AUTOCAN_CONTRIB_URL") or contribute.RECEIVER_URL).rstrip("/")
    url = urlsplit(base)
    if not (url.scheme == "https" or (url.scheme == "http" and url.hostname in LOCAL_HOSTS)) or not url.hostname:
        raise Stop("Geef het adres van de ontvanger (https://...) met --adres of AUTOCAN_CONTRIB_URL.")
    auth = {"Authorization": f"Bearer {token()}", "User-Agent": "autocan-inzendingen"}
    opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=community.tls_context()))
    old = load(args.map)
    items = {} if args.alles else dict(old)
    after, new, skipped = max(items, default=0), 0, 0
    while after is not None:
        try:
            with opener.open(urllib.request.Request(f"{base}/v1/export?after={after}&limit=500", headers=auth), timeout=60) as r:
                raw = r.read(MAX_PAGE + 1)
            if len(raw) > MAX_PAGE:
                raise Stop("Het antwoord van de ontvanger is te groot.")
            page = json.loads(raw)
            got, nxt = page["items"], page["next"]
            if not isinstance(got, list):
                raise ValueError
        except urllib.error.HTTPError as e:
            raise Stop(f"De ontvanger antwoordt {e.code}.") from None
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            raise Stop("De ontvanger is niet bereikbaar of antwoordt onleesbaar.") from None
        for item in got:
            if not valid(item):
                skipped += 1
                continue
            new += item["seq"] not in old
            items[item["seq"]] = item
        after = nxt if type(nxt) is int and nxt > after else None
        if not args.alles:
            save(args.map, items)       # page by page: an interrupted run goes on where it stopped
    save(args.map, items)
    print(f"{new} nieuw, {len(load(args.map))} inzendingen in {args.map}")
    if args.alles:
        print(f"{len(old.keys() - items.keys())} verwijderd die niet meer bij de ontvanger staan.")
    if skipped:
        print(f"{skipped} onleesbare overgeslagen.")


# ---- recipes ------------------------------------------------------------------------------------------------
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


def cmd_goedkeuren(args) -> None:
    item = find(args.map, args.id, "recipe", "part")
    folder: Path = args.community / "recipes"
    if item["kind"] == "part":
        return approve_part(item, args.community)
    try:
        raw_index = (folder / "index.json").read_bytes()
        listed = community.parse_index(raw_index)
        index = json.loads(raw_index)
    except Exception as e:  # noqa: BLE001
        raise Stop(f"community/recipes/index.json is niet leesbaar: {e}") from None
    pack, good = checked(item["data"], builtin_ids() | published_ids(folder))
    if hidden([g["recipe"] for g in good]):
        raise Stop("Niet goedgekeurd: het recept bevat verborgen tekens (stuurtekens of tekstrichting).")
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
        raise Stop("Niet goedgekeurd: de gemeenschapslijst zou te vol worden voor AutoCAN (aantal of grootte).")
    target = folder / rel
    if target.exists():
        raise Stop(f"Niet goedgekeurd: {rel} bestaat al.")
    community.parse_index(new_index)
    write(target, data, 0o644)
    write(folder / "index.json", new_index, 0o644)
    print(f"Geschreven: {target}\nen toegevoegd aan index.json. Kijk de wijziging na en commit ze zelf.")


def approve_part(item: dict, community_dir: Path) -> None:
    """The text goes in unchanged, after a person read it; AutoCAN checks it again when somebody imports it."""
    d, folder = item["data"], community_dir / "onderdelen"
    what, text = d.get("what"), d.get("text")
    if what not in knowledge.PART_EXT:
        raise Stop("Code (een flashmethode) komt niet in de lijst: lees ze en neem ze zelf over in AutoCAN.")
    if not isinstance(text, str) or hidden([text, d.get("name"), d.get("about")]) or contribute._KEY_RX.search(text):
        raise Stop("Niet goedgekeurd: verborgen tekens of sleutelmateriaal in de tekst.")
    if community.redact(text)[1]:
        raise Stop("Niet goedgekeurd: er staat nog iets in dat op een persoonlijk gegeven lijkt.")
    if knowledge.PART_EXT[what] == "json":
        try:
            json.loads(text)
        except (ValueError, RecursionError):
            raise Stop("Niet goedgekeurd: dit is geen geldig JSON-bestand.") from None
    data = text.encode("utf-8")
    sha = hashlib.sha256(data).hexdigest()
    make, model = (clean(item["car"].get(k))[:80] for k in ("make", "model"))
    rel = f"{what}/{slug(make) or 'algemeen'}-{sha[:16]}.{knowledge.PART_EXT[what]}"
    try:
        parts = knowledge.parse_parts((folder / "index.json").read_bytes())
    except Exception as e:  # noqa: BLE001
        raise Stop(f"community/onderdelen/index.json is niet leesbaar: {e}") from None
    if any(p["path"] == rel for p in parts):
        raise Stop("Dit onderdeel staat er al in.")
    parts.append({"what": what, "name": clean(d.get("name"))[:80], "about": clean(d.get("about"))[:1000], "make": make, "model": model,
                  "path": rel, "sha256": sha})
    index = (json.dumps({"schema": 1, "parts": parts}, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    knowledge.parse_parts(index)
    if len(data) > knowledge.MAX_PART or len(index) > knowledge.MAX_PARTS_BYTES:
        raise Stop("Niet goedgekeurd: dit onderdeel of de lijst wordt te groot voor AutoCAN.")
    write(folder / rel, data, 0o644)
    write(folder / "index.json", index, 0o644)
    print(f"Geschreven: {folder / rel}\nen toegevoegd aan de lijst. Heb je de tekst gelezen? Commit ze dan zelf.")


# ---- kennis -------------------------------------------------------------------------------------------------
def hexed(kind: str, value) -> str:
    """0X7e0 -> 0x7E0; what is not a clean number becomes empty."""
    s = clean(value).upper().replace("0X", "0x", 1)
    return s if knowledge.hex_ok(kind, s) else ""


def named(value) -> str:
    s = clean(value)
    return s if knowledge.name_ok(s) and not community.redact(s)[1] else ""


def build_cars(items: list[dict], known: set[str]) -> list[dict]:
    """Per make and model: numbers and counts of people. No contributor, no free text, no wish, no part number of one car."""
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


def cmd_kennis(args) -> None:
    cars = build_cars(list(load(args.map).values()), function_ids(args.community))
    data = (json.dumps({"schema": 1, "cars": cars}, ensure_ascii=False, indent=1) + "\n").encode("utf-8")
    knowledge.parse_cars(data)
    if len(data) > knowledge.MAX_CARS_BYTES or len(cars) > knowledge.MAX_CARS:
        raise Stop("De kennis is te groot voor AutoCAN.")
    target = args.community / "kennis" / "index.json"
    changed = not target.exists() or json.loads(target.read_bytes()) != json.loads(data)
    if changed:
        write(target, data, 0o644)
    print(f"{len(cars)} auto's in {target}: " + ("bijgewerkt. Kijk de wijziging na en commit ze zelf." if changed else "niets veranderd."))


def cmd_bijwerken(args) -> None:
    args.alles = True
    cmd_ophalen(args)
    cmd_kennis(args)
    cmd_overzicht(args)


# ---- bewaar -------------------------------------------------------------------------------------------------
def cmd_bewaar(args) -> None:
    item = find(args.map, args.id, "part")
    data = item["data"]
    path = args.map / "onderdelen" / f"onderdeel-{hashlib.sha256(item['id'].encode()).hexdigest()[:16]}.txt"
    write(path, clean(data.get("text"), one_line=False).encode("utf-8"))
    print(f"{path}\n{clean(data.get('what'))}: {clean(data.get('name'))}\n{clean(data.get('about'))}")
    print("Alleen om te lezen. Voer dit niet uit.")


# ---- overzicht ----------------------------------------------------------------------------------------------
def esc(value) -> str:
    return html.escape(value, quote=True)


def car_name(item: dict) -> str:
    car = item["car"]
    return " ".join(filter(None, (clean(car.get(k))[:80] for k in ("make", "model", "year", "engine")))) or "Onbekende auto"


def people(n: int) -> str:
    return "1 mens" if n == 1 else f"{n} mensen"


def table(head: list[str], rows: list[list[str]]) -> str:
    """Cells are plain text here and are escaped here."""
    cells = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in row) + "</tr>" for row in rows)
    return "<div class=wide><table><tr>" + "".join(f"<th>{esc(h)}</th>" for h in head) + "</tr>" + cells + "</table></div>"


def section(title: str, body: str) -> str:
    return f"<section><h2>{esc(title)}</h2>{body or '<p class=q>Nog niets.</p>'}</section>"


def s_locks(items: list[dict]) -> str:
    groups: dict[tuple, dict] = {}
    for i in items:
        d = i["data"]
        key = (car_name(i), *(clean(d.get(k)) for k in ("module", "service", "nrc")))
        g = groups.setdefault(key, {"who": set(), "want": {}, "where": set()})
        g["who"].add(i["contributor"])
        g["want"].setdefault(clean(d.get("want")), set()).add(i["contributor"])
        g["where"].add(" ".join(f"{n} {clean(d.get(k))}" for k, n in (("address", "adres"), ("id", "id"), ("level", "niveau"))
                                if clean(d.get(k))))
    rows = []
    for (car, module, service, nrc), g in sorted(groups.items(), key=lambda kv: (-len(kv[1]["who"]), kv[0])):
        wants = sorted(g["want"], key=lambda w: -len(g["want"][w]))
        rows.append([people(len(g["who"])), car, module or "?", service or "-", nrc or "-", " | ".join(filter(None, wants)),
                     " | ".join(sorted(filter(None, g["where"])))])
    return table(["Wie", "Auto", "Module", "Dienst", "NRC", "Wat ze wilden", "Waar"], rows) if rows else ""


def s_results(items: list[dict]) -> str:
    cars: dict[str, dict] = {}
    for i in items:
        d = i["data"]
        row = cars.setdefault(car_name(i), {}).setdefault(clean(d.get("what")), {})
        outcome = clean(d.get("outcome"))
        row.setdefault(outcome, set()).add(i["contributor"])
        if outcome == "refused" and clean(d.get("nrc")):
            row.setdefault("nrc", {}).setdefault(clean(d.get("nrc")).upper(), set()).add(i["contributor"])
    out = ""
    for car, functions in sorted(cars.items()):
        rows = []
        for what, row in sorted(functions.items()):
            count = {k: str(len(row.get(k, ()))) for k in ("ok", "refused", "failed", "undone")}
            codes = ", ".join(f"NRC {c}: {len(w)}" for c, w in sorted(row.get("nrc", {}).items()))
            if codes:
                count["refused"] += f" ({codes})"
            rows.append([what, *count.values()])
        out += f"<h3>{esc(car)}</h3>" + table(["Functie", "Gelukt", "Geweigerd", "Mislukt", "Ongedaan"], rows)
    return out


def s_recipes(items: list[dict], folder: Path) -> str:
    out = ""
    taken = builtin_ids() | published_ids(folder)
    for i in items:
        entries = [obj(obj(e).get("recipe")) for e in seq_of(obj(i["data"].get("pack")).get("recipes"))]
        names = ", ".join(f"{clean(r.get('id'))} ({clean(r.get('name_nl'))})" for r in entries) or "zonder recept"
        try:
            checked(i["data"], taken)
            verdict = f"<p>Komt door de controle.</p><p><code>goedkeuren {esc(i['id'])}</code></p>"
        except Stop as why:
            verdict = f"<p class=no>Afgekeurd: {esc(str(why))}</p>"
        out += f"<article><h3>{esc(names)}</h3><p class=q>{esc(car_name(i))}</p>{verdict}</article>"
    return out


def s_cars(items: list[dict]) -> str:
    settings: dict[tuple, set] = {}
    modules: dict[tuple, set] = {}
    for i in items:
        car, who = car_name(i), i["contributor"]
        did = clean(i["data"].get("settings_did"))
        if did:
            settings.setdefault((car, did), set()).add(who)
        for m in map(obj, seq_of(i["data"].get("modules"))):
            head = (car, clean(m.get("name")), clean(m.get("address")))
            for ident in list(map(obj, seq_of(m.get("ident")))) or [{}]:
                modules.setdefault((*head, clean(ident.get("did")), clean(ident.get("value"))), set()).add(who)
    out = ""
    if settings:
        out += "<h3>Gevonden instellingen-DID</h3>" + table(
            ["Auto", "DID", "Wie"], [[*k, people(len(w))] for k, w in sorted(settings.items())])
    if modules:
        out += "<h3>Modules en onderdeelnummers</h3>" + table(
            ["Auto", "Module", "Adres", "DID", "Waarde", "Wie"], [[*k, people(len(w))] for k, w in sorted(modules.items())])
    return out


def s_parts(items: list[dict]) -> str:
    out = ""
    for i in items:
        d = i["data"]
        text = clean(d.get("text"), one_line=False)
        more = "\n[ingekort: gebruik bewaar voor het hele bestand]" if len(text) > SHOWN_TEXT else ""
        out += (f"<details><summary>{esc(clean(d.get('what')))}: {esc(clean(d.get('name')))} "
                f"<span class=q>{esc(car_name(i))}</span></summary><p>{esc(clean(d.get('about')))}</p>"
                f"<pre>{esc(text[:SHOWN_TEXT] + more)}</pre><p><code>bewaar {esc(i['id'])}</code> · <code>goedkeuren {esc(i['id'])}</code></p></details>")
    return out


def s_ideas(items: list[dict]) -> str:
    ideas: dict[str, tuple[str, set, set]] = {}
    for i in items:
        text = clean(i["data"].get("text"))
        _, who, cars = ideas.setdefault(text.lower(), (text, set(), set()))
        who.add(i["contributor"])
        cars.add(car_name(i))
    return "".join(f"<article><p>{esc(t)}</p><p class=q>{people(len(w))} · {esc(', '.join(sorted(c)))}</p></article>"
                   for t, w, c in sorted(ideas.values(), key=lambda v: -len(v[1])))


def s_errors(items: list[dict]) -> str:
    groups: list[dict] = []
    for i in items:
        d = i["data"]
        where, text = clean(d.get("where")), clean(d.get("text"), one_line=False).strip()
        last = text.split("\n")[-1][:300]
        # numbers, addresses and quoted values differ between two reports of the same fault
        shape = re.sub(r"'[^']*'|\"[^\"]*\"|0x[0-9a-f]+|\d+", "#", last.lower())
        g = next((g for g in groups if g["where"] == where and
                  (g["shape"] == shape or difflib.SequenceMatcher(None, g["shape"], shape).ratio() > 0.9)), None)
        if g is None:
            g = {"where": where, "shape": shape, "last": last, "text": text, "n": 0, "who": set()}
            groups.append(g)
        g["n"] += 1
        g["who"].add(i["contributor"])
    return "".join(
        f"<article><h3>{esc(g['last'])}</h3><p class=q>{esc(g['where'])} · {g['n']} "
        f"{'melding' if g['n'] == 1 else 'meldingen'} van {people(len(g['who']))}</p>"
        f"<details><summary>Voorbeeld</summary><pre>{esc(g['text'])}</pre></details></article>"
        for g in sorted(groups, key=lambda g: (-len(g["who"]), -g["n"])))


STYLE = """
:root{color-scheme:light dark;--bg:#fbfaf8;--fg:#1d1c1a;--q:#6b6862;--line:#dedbd4;--no:#a32d20}
@media (prefers-color-scheme: dark){:root{--bg:#161513;--fg:#ecebe7;--q:#a19d95;--line:#34322e;--no:#ff9c8c}}
body{margin:0 auto;max-width:62rem;padding:1rem;background:var(--bg);color:var(--fg);font:16px/1.5 system-ui,sans-serif}
h1{font-size:1.4rem}h2{font-size:1.15rem;margin-top:2.5rem;border-bottom:1px solid var(--line)}h3{font-size:1rem;margin-bottom:.3rem}
.q{color:var(--q)}.no{color:var(--no)}.wide{overflow-x:auto}table{border-collapse:collapse;width:100%}
th,td{text-align:left;vertical-align:top;padding:.35rem .6rem .35rem 0;border-bottom:1px solid var(--line)}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:.85rem;max-height:24rem;overflow:auto}
code,h3,p{overflow-wrap:anywhere}article,details{border-bottom:1px solid var(--line);padding:.4rem 0}summary{cursor:pointer}
"""


def cmd_overzicht(args) -> None:
    items = list(load(args.map).values())
    kind: dict[str, list[dict]] = {}
    for i in items:
        kind.setdefault(i["kind"], []).append(i)
    body = (
        f"<h1>Inzendingen</h1><p class=q>{len(items)} inzendingen van {people(len({i['contributor'] for i in items}))}, "
        f"gemaakt {time.strftime('%Y-%m-%d %H:%M')}. Alles hieronder komt van buiten: lees het, voer niets uit. "
        "Opdrachten: <code>python scripts/inzendingen.py …</code></p>"
        + section("Zit nog op slot", s_locks(kind.get("lock", [])))
        + section("Per auto en functie", s_results(kind.get("result", [])))
        + section("Nieuwe recepten", s_recipes(kind.get("recipe", []), args.community / "recipes"))
        + section("Auto's en modules", s_cars(kind.get("car", [])))
        + section("Ingestuurde onderdelen", s_parts(kind.get("part", [])))
        + section("Ideeën", s_ideas(kind.get("idea", [])))
        + section("Fouten", s_errors(kind.get("error", []))))
    page = ('<!doctype html><html lang="nl"><head><meta charset="utf-8">'
            '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'">'
            '<meta name="viewport" content="width=device-width, initial-scale=1"><title>Inzendingen</title>'
            f"<style>{STYLE}</style></head><body>{body}</body></html>")
    out = args.map / "overzicht.html"
    write(out, page.encode("utf-8"))
    print(out)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Lokale inbox voor AutoCAN-inzendingen.")
    ap.add_argument("--map", type=Path, default=Path(os.environ.get("AUTOCAN_INZENDINGEN") or "~/.autocan-inzendingen"),
                    help="waar de inzendingen staan (standaard ~/.autocan-inzendingen of AUTOCAN_INZENDINGEN)")
    ap.add_argument("--community", type=Path, default=ROOT / "community", help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ophalen", help="alles wat nieuw is binnenhalen")
    p.add_argument("--adres", help="adres van de ontvanger (of AUTOCAN_CONTRIB_URL)")
    p.add_argument("--alles", action="store_true", help="opnieuw vanaf het begin; wat daar gewist is verdwijnt ook hier")
    p.set_defaults(run=cmd_ophalen)
    p = sub.add_parser("bijwerken", help="alles ophalen, de kennis per auto en het overzicht vernieuwen")
    p.add_argument("--adres", help="adres van de ontvanger (of AUTOCAN_CONTRIB_URL)")
    p.set_defaults(run=cmd_bijwerken)
    sub.add_parser("kennis", help="wat werkt per auto in community/kennis zetten").set_defaults(run=cmd_kennis)
    sub.add_parser("overzicht", help="een HTML-pagina maken").set_defaults(run=cmd_overzicht)
    for name, fn, text in (("bewaar", cmd_bewaar, "een onderdeel als tekstbestand bewaren"),
                           ("goedkeuren", cmd_goedkeuren, "een recept of onderdeel in community/ zetten")):
        p = sub.add_parser(name, help=text)
        p.add_argument("id")
        p.set_defaults(run=fn)
    args = ap.parse_args(argv)
    args.map = args.map.expanduser()
    try:
        args.run(args)
    except Stop as e:
        print(clean(str(e)), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
