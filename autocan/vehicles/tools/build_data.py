"""Build the bundled data packs in autocan/vehicles/data from freshly downloaded sources (developer tool).

    python -I build_data.py --obdb <dir from fetch_obdb.py> --opendbc <dir with *.dbc + LICENSE> \
                            --dtc <dir with OBDex + Wal33D files> --out autocan/vehicles/data

Sources and licences (docs/research/datasources.md):
- OBDb signalsets https://github.com/OBDb  CC-BY-SA-4.0  -> data/obdb/ (one gzip JSON per make + index.json + LICENSE + NOTICE)
- commaai/opendbc DBC files (MIT)                         -> data/opendbc/ (gzip per DBC + index.json + LICENSE)
- OBDex generic DTCs (data CC0-1.0)                       -> data/dtc/obdex_generic.json.gz
- Wal33D/dtc-database chrysler/dodge/jeep lists (MIT)     -> data/dtc/wal33d_fca.json.gz
Changes made to the OBDb data (CC-BY-SA requires saying so): files are minified JSON, grouped per make, nothing else.
"""
from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "kb" / "data"))

SKIP_REPOS = {"editor.obdb.community", "logformatter.obdb.community", "obdb.community", "pidhunter.obdb.community",
              "vscode-obdb", ".github", ".schemas"}
MULTI_WORD_MAKES = ["Alfa-Romeo", "Land-Rover", "Mercedes-Benz", "Rolls-Royce", "Aston-Martin"]
ALIASES = {"vw": "volkswagen", "vauxhall": "vauxhallopel", "opel": "vauxhallopel", "landrover": "landrover",
           "seat": "seat", "mercedes": "mercedesbenz"}
GENERIC_REPO = "SAEJ1979"


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def make_key(text: str) -> str:
    n = norm(text)
    return ALIASES.get(n, n)


def gz_json(path: Path, obj) -> int:
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True).encode("utf-8")
    path.write_bytes(gzip.compress(data, 9, mtime=0))
    return path.stat().st_size


def split_repo(name: str, names: set[str]) -> tuple[str, str | None, str]:
    """-> (make_key, model or None, make display name). A make is a repo without a hyphen (or one of MULTI_WORD_MAKES)."""
    for mw in MULTI_WORD_MAKES:
        disp = mw if mw == "Mercedes-Benz" else mw.replace("-", " ")
        if name.lower() == mw.lower():
            return make_key(mw), None, disp
        if name.lower().startswith(mw.lower() + "-"):
            return make_key(mw), name[len(mw) + 1:].replace("-", " "), disp
    makes = {n for n in names if "-" not in n and n not in SKIP_REPOS}
    best = None
    for p in makes:
        if p != name and name.lower().startswith(p.lower() + "-") and (best is None or len(p) > len(best)):
            best = p
    if best is None and "-" in name:
        first = name.split("-", 1)[0]
        best = next((p for p in makes if p.lower() == first.lower()), first)
    if best is None:
        best, model = name, None
    else:
        model = name[len(best) + 1:].replace("-", " ")
    disp = best if len(best) <= 4 or not best.isupper() else best.title()
    return make_key(best), model, disp


def build_obdb(src: Path, out: Path, fetched: str) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    (out / "makes").mkdir(exist_ok=True)
    idx = json.loads((src / "_index.json").read_text())
    names = {r["name"] for r in idx if r["name"] not in SKIP_REPOS}
    makes: dict[str, dict] = {}
    empty: list[str] = []
    empty_models: dict[str, dict] = {}
    generic = None
    for r in sorted(idx, key=lambda r: r["name"].lower()):
        if r["name"] in SKIP_REPOS:
            continue
        loaded = {f["name"][:-5]: json.loads((src / "raw" / r["name"] / f["name"]).read_text()) for f in r["files"]}
        if not any(d.get("commands") for d in loaded.values()):              # a file without commands is an empty repository too
            empty.append(r["name"])
            ekey, emodel, edisp = split_repo(r["name"], names)
            empty_models.setdefault(ekey, {"name": edisp, "models": []})["models"].append(emodel or "")
            continue
        sets: dict[str, dict] = loaded
        entry = {"repo": r["name"], "pushed": r["pushed"], "blobs": {f["name"][:-5]: f["blob"] for f in r["files"]},
                 "sets": sets}
        if r["name"] == GENERIC_REPO:
            generic = entry
            continue
        key, model, disp = split_repo(r["name"], names)
        m = makes.setdefault(key, {"name": disp, "fallback": None, "models": {}})
        if model is None:
            m["fallback"] = entry
            m["name"] = disp
        else:
            m["models"][model] = entry
    index = {"source": "https://github.com/OBDb", "license": "CC-BY-SA-4.0", "fetched": fetched,
             "makes": {}, "empty_repos": sorted(empty), "empty_models": empty_models, "generic": None}
    total = 0
    for key, m in sorted(makes.items()):
        fn = f"makes/{key}.json.gz"
        total += gz_json(out / fn, m)

        def stat(e):
            sig = cmd = 0
            for s in e["sets"].values():
                cmd += len(s.get("commands", []))
                sig += sum(len(c.get("signals", [])) for c in s.get("commands", []))
            return {"repo": e["repo"], "files": sorted(e["sets"]), "commands": cmd, "signals": sig}
        index["makes"][key] = {"name": m["name"], "file": fn,
                               "fallback": stat(m["fallback"]) if m["fallback"] else None,
                               "models": {mod: stat(e) for mod, e in sorted(m["models"].items())}}
    if generic:
        total += gz_json(out / "makes/_saej1979.json.gz", generic)
        index["generic"] = {"file": "makes/_saej1979.json.gz", "repo": generic["repo"],
                            "commands": len(generic["sets"]["default"]["commands"])}
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":"), sort_keys=True), encoding="utf-8")
    print("obdb:", len(makes), "makes,", sum(len(m["models"]) for m in makes.values()), "models,", len(empty),
          "empty repos,", total // 1024, "kB gz")
    return index


def build_opendbc(src: Path, out: Path, commit: str) -> None:
    out.mkdir(parents=True, exist_ok=True)
    bo = re.compile(r"^BO_\s+(\d+)\s+(\w+)\s*:\s*(\d+)\s+(\w+)", re.M)
    index = {"source": "https://github.com/commaai/opendbc", "license": "MIT", "commit": commit, "files": {}}
    for p in sorted(src.glob("*.dbc")):
        text = p.read_text(encoding="latin-1")
        (out / (p.name + ".gz")).write_bytes(gzip.compress(text.encode("latin-1"), 9, mtime=0))
        msgs = bo.findall(text)
        index["files"][p.name] = {"messages": len(msgs),
                                  "ids": sorted({int(i) & 0x1FFFFFFF for i, _n, _d, _s in msgs if int(i) & 0x1FFFFFFF != 0x1FFFFFFF})}
    (out / "LICENSE").write_text((src / "LICENSE").read_text(), encoding="utf-8")
    (out / "index.json").write_text(json.dumps(index, separators=(",", ":")), encoding="utf-8")
    print("opendbc:", len(index["files"]), "dbc files,", sum(f.stat().st_size for f in out.glob("*.gz")) // 1024, "kB gz")


_LIKE = {"high": "h", "medium": "m", "low": "l"}
_DIFF = {"easy": "e", "medium": "m", "hard": "h", "shop_only": "s"}


def build_dtc(src: Path, out: Path, kb_codes: set[str]) -> None:
    from build_dtc_nl import translate
    out.mkdir(parents=True, exist_ok=True)
    obdex = json.loads((src / "obdex_generic.json").read_text())
    pack: dict[str, dict] = {}
    for e in obdex:
        code = e["code"]
        item: dict = {"t": e["title"]["en"]}
        if code not in kb_codes:
            item["nl"] = translate(e["title"]["en"])          # automatic Dutch, only for codes the kb does not have yet
        causes = [[c["id"], c["label"]["en"], _LIKE.get(c.get("likelihood"), "m")] for c in e.get("common_causes", [])[:5]]
        if causes:
            item["c"] = causes
        sym = [s["en"] for s in e.get("symptoms", [])[:4]]
        if sym:
            item["s"] = sym
        rep = e.get("repair")
        if rep:
            item["r"] = [_DIFF.get(rep.get("difficulty"), "m"), 1 if rep.get("diy_possible") else 0,
                         (rep.get("estimated_cost_eur") or [None, None])[0], (rep.get("estimated_cost_eur") or [None, None])[1],
                         (rep.get("estimated_hours") or [None, None])[0], (rep.get("estimated_hours") or [None, None])[1]]
        fl = e.get("flags") or {}
        bits = (1 if fl.get("mil") else 0) | (2 if fl.get("emissions_relevant") else 0) | \
               (4 if fl.get("drive_cycle_required") else 0) | (8 if fl.get("limp_mode_possible") else 0)
        item["f"] = bits
        if e.get("related_codes"):
            item["rel"] = e["related_codes"][:8]
        pack[code] = item
    n = gz_json(out / "obdex_generic.json.gz", {"source": "https://github.com/foerbsnavi/OBDex", "license": "CC0-1.0",
                                                 "commit": "9ba1ffa095f3140d9e21b985b322ddea3134bb60", "codes": pack})
    print("obdex:", len(pack), "codes,", n // 1024, "kB gz")
    fca: dict[str, dict[str, list[str]]] = {}
    line = re.compile(r"^([PBCU][0-9A-F]{4})\s*-\s*(.+?)\s*$")
    for make in ("chrysler", "dodge", "jeep"):
        for raw in (src / f"{make}_codes.txt").read_text(encoding="utf-8", errors="replace").splitlines():
            m = line.match(raw)
            if not m:
                continue
            titles = fca.setdefault(m.group(1), {}).setdefault(make, [])
            if m.group(2) not in titles:
                titles.append(m.group(2))
    # Dutch (automatic) per distinct English title
    nl: dict[str, str] = {}
    for code, per in fca.items():
        for titles in per.values():
            for t in titles:
                nl.setdefault(t, translate(t))
    n = gz_json(out / "wal33d_fca.json.gz", {"source": "https://github.com/Wal33D/dtc-database", "license": "MIT",
                                              "commit": "04c43d72e7db7197658b6f72fe582c5076d9eee8",
                                              "files": "data/source-data/{chrysler,dodge,jeep}_codes.txt",
                                              "codes": fca, "nl": nl})
    print("wal33d fca:", len(fca), "codes,", n // 1024, "kB gz")
    for name in ("LICENSE-DATA-obdex", "LICENSE-wal33d"):
        (out / name.replace("LICENSE-DATA-obdex", "LICENSE-OBDex-CC0").replace("LICENSE-wal33d", "LICENSE-Wal33D-MIT")).write_text(
            (src / name).read_text(), encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--obdb", type=Path, required=True)
    ap.add_argument("--fetched", required=True, help="the day the OBDb files were downloaded, YYYY-MM-DD")
    ap.add_argument("--opendbc", type=Path, help="leave out to keep the DBC files as they are")
    ap.add_argument("--dtc", type=Path, help="leave out to keep the fault code files as they are")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--opendbc-commit", default="27fa1c5d8eed3238a0a78c52ff5abb6cdc807bd2")
    a = ap.parse_args()
    kb_codes = set(json.loads((HERE.parents[1] / "kb" / "data" / "dtc_generic.json").read_text()))
    build_obdb(a.obdb, a.out / "obdb", a.fetched)
    if a.opendbc:
        build_opendbc(a.opendbc, a.out / "opendbc", a.opendbc_commit)
    if a.dtc:
        build_dtc(a.dtc, a.out / "dtc", kb_codes)


if __name__ == "__main__":
    main()
