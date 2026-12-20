"""Download every non-empty OBDb signalset (signalsets/v3/*.json) into a scratch directory.

Run once by the developer, never by the app:  python fetch_obdb.py <out_dir>
Source: https://github.com/OBDb (org), CC-BY-SA-4.0 (see vehicles/data/obdb/LICENSE and NOTICE).
Polite: 4 workers, a pause between requests, listing through `gh api` (authenticated), files through
raw.githubusercontent.com. A file of 25 bytes or fewer is an empty signalset (`{"commands": []}`) and is skipped.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

PAUSE = 0.15
EMPTY_MAX = 25


def gh(path: str, *extra: str) -> str:
    for attempt in range(4):
        p = subprocess.run(["gh", "api", path, *extra], capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return p.stdout
        if "404" in p.stderr or "Not Found" in p.stderr:
            return ""
        time.sleep(2 * (attempt + 1))
    return ""


def fetch(url: str) -> bytes:
    """curl (the system Python on macOS has no CA bundle)."""
    for attempt in range(4):
        p = subprocess.run(["curl", "-sfL", "--max-time", "60", url], capture_output=True, timeout=90)
        if p.returncode == 0:
            return p.stdout
        time.sleep(2 * (attempt + 1))
    print("FAILED", url, file=sys.stderr)
    return b""


def main(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    repos = []
    for line in gh("orgs/OBDb/repos?per_page=100", "--paginate", "--jq",
                   '.[]|[.name,.default_branch,.pushed_at,(.license.spdx_id // ""),.archived]|@tsv').splitlines():
        name, branch, pushed, lic, arch = line.split("\t")
        if not name.startswith("."):
            repos.append({"name": name, "branch": branch, "pushed": pushed, "license": lic})
    print(len(repos), "repos", file=sys.stderr)
    (out / "_repos.json").write_text(json.dumps(repos))

    def work(r: dict) -> dict:
        time.sleep(PAUSE)
        listing = gh(f"repos/OBDb/{r['name']}/contents/signalsets/v3")
        files = []
        try:
            items = json.loads(listing) if listing else []
        except ValueError:
            items = []
        for it in items:
            if not re.fullmatch(r"(default|\d{4}-\d{4})\.json", it.get("name", "")) or it.get("size", 0) <= EMPTY_MAX:
                continue
            time.sleep(PAUSE)
            body = fetch(it["download_url"])
            if len(body) > EMPTY_MAX:
                d = out / "raw" / r["name"]
                d.mkdir(parents=True, exist_ok=True)
                (d / it["name"]).write_bytes(body)
                files.append({"name": it["name"], "size": len(body), "blob": it["sha"]})
        return {**r, "files": files}

    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(work, repos))
    (out / "_index.json").write_text(json.dumps(res))
    print("klaar:", sum(1 for r in res if r["files"]), "repos met data,", sum(len(r["files"]) for r in res), "bestanden",
          file=sys.stderr)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
