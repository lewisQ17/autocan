"""Live audit of the script library on the simulated cars: the REAL app (`python -m autocan --sim-auto <car>`), every library script
installed and switched on, the simulator driven for a few minutes, and then what really happened is read back through the API
(signals that arrived, warnings of the engine, lines of the script log).

    PYTHONPATH=. .venv/bin/python tests/scriptlib/audit_live.py --out /tmp/audit.json [--seconds 300] [--cars giulia,golf,...]
    PYTHONPATH=. .venv/bin/python tests/scriptlib/audit_live.py --docs docs/SCRIPTS.md --from /tmp/audit.json

Simulation only: nothing here says anything about a real car. The simulator drives in real time, so this takes minutes.

Cars run ONE AT A TIME (each in its own app with its own AUTOCAN_HOME and port) and every car has a hard time limit (--car-limit,
seconds, default 1500): when it is reached the car is written down as incomplete, its app is stopped and the next car starts. The
result file is rewritten after every car, so a killed run keeps what it measured. Every app that was started is stopped again, also on
Ctrl-C, SIGTERM and on an error (own process group; an atexit hook as the last net).
"""
from __future__ import annotations

import argparse
import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# the database a person loads for the car (CAN-monitor, tab DBC); the make scripts read dbc.* values that only exist after that
DBC_FOR = {"golf": "vw_mqb", "corolla": "toyota_prius_2010_pt", "focus": "ford_cgea1_2_ptcan_2011", "ev": "byd_atto3"}
CARS = ("giulia", "golf", "corolla", "focus", "ev", "oude", "x29")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CarTimeout(Exception):
    """The hard time limit of one car was reached."""


_STARTED: list[subprocess.Popen] = []


def stop_app(proc: subprocess.Popen) -> None:
    """Stop an app and everything it started (its own process group); kill it when it does not stop in time."""
    if proc.poll() is None:
        for sig, wait in ((signal.SIGTERM, 8), (signal.SIGKILL, 5)):
            try:
                os.killpg(proc.pid, sig)
            except (ProcessLookupError, PermissionError):
                break
            try:
                proc.wait(timeout=wait)
                break
            except subprocess.TimeoutExpired:
                continue
    if proc in _STARTED:
        _STARTED.remove(proc)


def _stop_all(*_a) -> None:
    for pr in list(_STARTED):
        stop_app(pr)


def call(base: str, path: str, body: dict | None = None, method: str | None = None, timeout: float = 20):
    data = json.dumps(body).encode() if body is not None else (b"{}" if method == "POST" else None)
    req = urllib.request.Request(base + path, data=data, method=method or ("POST" if data is not None else "GET"),
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return {"_error": e.code, "_body": e.read().decode(errors="replace")[:300]}
    except (urllib.error.URLError, OSError, ValueError) as e:  # a slow or gone app must not stall the audit
        return {"_error": 0, "_body": f"{type(e).__name__}: {e}"[:300]}


def run_car(car: str, seconds: int, only: set[str] | None = None, batch: int = 8, limit: int = 1500) -> dict:
    """Measure one car. `seconds` = observation time per group of `batch` scripts (shortened when the whole car would not fit in
    `limit` seconds); at `limit` the car is written down as incomplete and its app is stopped."""
    home = Path(tempfile.mkdtemp(prefix=f"ac_audit_{car}_"))
    port = free_port()
    log = open(home / "server.log", "w")
    args = [sys.executable, "-m", "autocan", "--sim"] + (["--sim-auto", car] if car != "giulia" else []) + ["--no-browser", "--port", str(port)]
    deadline = time.time() + limit
    proc = subprocess.Popen(args, cwd=str(ROOT), env={**os.environ, "AUTOCAN_HOME": str(home), "PYTHONPATH": str(ROOT)},
                            stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    _STARTED.append(proc)
    base = f"http://127.0.0.1:{port}"
    out: dict = {"car": car, "scripts": {}, "limit_s": limit}
    seen_ever: dict[str, float] = {}

    def check() -> None:
        if time.time() > deadline:
            raise CarTimeout(f"hard time limit of {limit} s reached")
        if proc.poll() is not None:
            raise RuntimeError("the app stopped by itself: " + (home / "server.log").read_text()[-600:])

    try:
        for _ in range(100):
            check()
            st = call(base, "/api/state", timeout=5)
            if (st.get("conn") or {}).get("state") == "connected":
                break
            time.sleep(0.4)
        else:
            raise RuntimeError("app did not start: " + (home / "server.log").read_text()[-800:])
        if car in DBC_FOR:
            call(base, "/api/dbc/load", {"name": DBC_FOR[car]}, "POST")
        call(base, "/api/scan", {}, "POST")
        for _ in range(240):
            check()
            st = call(base, "/api/state", timeout=5)
            if any(j["kind"] == "scan" and j["state"] in ("done", "failed") for j in st.get("jobs", [])):
                break
            time.sleep(1)
        lib = call(base, "/api/scripts/library")
        if "items" not in lib:
            raise RuntimeError(f"no library: {lib}")
        items = [i for i in lib["items"] if not only or i["id"] in only]
        out["library_before"] = {i["id"]: {"compatible": i["compatible"], "why": i["why"],
                                           "check": {"signals": {k: v["state"] for k, v in (i.get("check") or {}).get("signals", {}).items()},
                                                     "actions": (i.get("check") or {}).get("actions", {})}} for i in items}
        out["evidence"] = lib.get("evidence")
        out["car_profile"] = lib.get("car")
        from autocan.script.names import canonical
        n_batches = max(1, -(-len(items) // batch))
        # each group costs its observation time plus ~12 s to install, enable, read back and delete
        fit = int((deadline - time.time()) / n_batches) - 12
        seconds = max(20, min(seconds, fit))
        out["seconds_per_batch"] = seconds
        t_start = time.time()
        for b0 in range(0, len(items), batch):
            check()
            chunk = items[b0:b0 + batch]
            live: dict[str, dict] = {}
            try:
                for it in chunk:
                    r = call(base, f"/api/scripts/library/{it['id']}/install", {}, "POST")
                    if r.get("_error"):
                        out["scripts"][it["id"]] = {"install_error": r}
                        continue
                    e = call(base, f"/api/scripts/{r['script_id']}/enable", {}, "POST")
                    out["scripts"][it["id"]] = {"script_id": r["script_id"], "enable_error": e.get("_body") if e.get("_error") else None,
                                                "needs": it["needs_signals"], "optional": it["optional_signals"], "actions": it["needs_actions"]}
                    live[it["id"]] = out["scripts"][it["id"]]
                seen_batch: dict[str, float] = {}
                warn_batch: dict[str, set[str]] = {k: set() for k in live}
                t0 = time.time()
                events_done: set[str] = set()
                while time.time() - t0 < seconds:
                    check()
                    time.sleep(4)
                    # trip events on a schedule, so scripts that wait for "start rit" / "einde rit" really get them (stop, start, stop)
                    el = time.time() - t0
                    for name, at, path in (("stop1", 3, "/api/trip/stop"), ("start", 8, "/api/trip/start"), ("stop2", seconds - 8, "/api/trip/stop")):
                        if name not in events_done and el >= at:
                            events_done.add(name)
                            r = call(base, path, {}, "POST")
                            out.setdefault("trip_calls", []).append({"at": round(el), "path": path, "error": r.get("_body") if r.get("_error") else None})
                    sig = call(base, "/api/signals").get("values", {})
                    now = time.time()
                    for k, v in sig.items():
                        if v.get("v") is not None and now - float(v.get("t") or 0) < 10:
                            seen_batch.setdefault(k, now - t0)
                            seen_ever.setdefault(k, now - t_start)
                    by_sid = {s["id"]: s for s in call(base, "/api/scripts").get("items", [])}
                    for lid, info in live.items():
                        s = by_sid.get(info.get("script_id"))
                        if s:
                            for w in s.get("active_warnings") or []:
                                warn_batch[lid].add(w.get("msg", ""))
                logs = call(base, "/api/scripts/log").get("items", [])
                lib_now = {i["id"]: i for i in call(base, "/api/scripts/library").get("items", [])}
                for lid, info in live.items():
                    need = [canonical(n) for n in info["needs"]]
                    info["needs_resolved"] = need
                    info["seen"] = {n: (n in seen_batch) for n in need}
                    info["warnings"] = sorted(warn_batch[lid])
                    entries = [e for e in logs if e.get("id") == info["script_id"]]
                    info["log_entries"] = len(entries)
                    info["log_kinds"] = sorted({e.get("kind") for e in entries})
                    info["log_sample"] = [e.get("text") for e in entries[:2]]
                    now_i = lib_now.get(lid) or {}
                    info["verdict_live"] = {"compatible": now_i.get("compatible"), "why": now_i.get("why")}
            except CarTimeout:
                # a group that did not finish is NOT measured: drop it, so the matrix shows "-" and not a false verdict
                for lid in live:
                    out["scripts"].pop(lid, None)
                raise
            finally:
                for info in live.values():
                    call(base, f"/api/scripts/{info['script_id']}", None, "DELETE", timeout=10)
            time.sleep(1)
        out["traceback"] = "Traceback" in (home / "server.log").read_text()
    except CarTimeout as e:
        out["incomplete"] = str(e)
    except Exception as e:  # one car going wrong must not take the others with it
        out["incomplete"] = f"{type(e).__name__}: {e}"[:900]
    finally:
        stop_app(proc)
        log.close()
    out["measured"] = len(out["scripts"])
    out["signals_seen"] = sorted(seen_ever)
    return out


def classify(info: dict) -> str:
    """One word per script and car, from what really happened in the run (never from the verdict):
    W werkt: the script reacted (a notice, a log line, a mark, a recording) during the test drive
    K klaar: every signal it reads arrived and it ran without an error; the situation it waits for did not occur (or it is an event script)
    M mist:  a signal it needs never arrived on this car, so it cannot do anything here (the library says so in plain words)
    F fout:  the engine logged an error for it"""
    if "script_id" not in info:
        return "F"
    kinds = set(info.get("log_kinds") or [])
    if "fout" in kinds:
        return "F"
    if any(not seen for seen in (info.get("seen") or {}).values()):
        return "M"
    reacted = {"melding", "log", "markeer", "start opname", "stop opname"} & kinds
    return "W" if reacted else "K"


def render_docs(audit: dict, dest: Path) -> None:
    sys.path.insert(0, str(ROOT))
    from autocan.script.library import Library
    from autocan.script.library.header import category_label
    from autocan.sim.registry import PROFILES
    lib = Library()
    cars = [c for c in CARS if c in audit]
    rows: list[str] = []
    cat_rows: dict[str, list[str]] = {}
    mismatches: list[str] = []
    tally = {c: {"W": 0, "K": 0, "M": 0, "F": 0, "ja": 0, "deels": 0, "nee": 0, "?": 0} for c in cars}
    for ls in lib.all():
        cells = []
        for c in cars:
            info = audit[c]["scripts"].get(ls.id)
            if info is None:
                cells.append("-")
                continue
            k = classify(info)
            tally[c][k] += 1
            v = (info.get("verdict_live") or {}).get("compatible") or "?"
            tally[c][v if v in ("ja", "deels", "nee") else "?"] += 1
            cells.append(f"{k} {v}")
            missing = [n for n, ok in (info.get("seen") or {}).items() if not ok]
            if v == "ja" and missing:
                mismatches.append(f"`{ls.id}` op {c}: oordeel ja, maar {', '.join(missing)} kwam nooit binnen")
            if v == "nee" and k in ("W",):
                mismatches.append(f"`{ls.id}` op {c}: oordeel nee, maar het script reageerde wel")
        cat_rows.setdefault(ls.category, []).append(f"| `{ls.id}` | " + " | ".join(cells) + " |")
    head = "| Script | " + " | ".join(c for c in cars) + " |\n|---|" + "|".join("---" for _ in cars) + "|"
    out = [f"## De matrix\n\nElke cel: **wat het script werkelijk deed** op die gesimuleerde auto, dan het oordeel van de bibliotheek op dat moment (ja, deels, nee).\n",
           "W = reageerde tijdens de testrit, K = alles komt binnen maar de situatie waar het op wacht kwam niet voor, M = een waarde die het script nodig heeft kwam nooit binnen (de bibliotheek zegt dat in gewone woorden), F = fout.\n",
           "Totalen per auto (W, K, M, F = wat het script deed; ja, deels, nee = het oordeel van de bibliotheek):\n",
           "| Auto | Gemeten | W | K | M | F | ja | deels | nee |\n|---|---|---|---|---|---|---|---|---|"]
    for c in cars:
        t = tally[c]
        n = len(audit[c]["scripts"])
        out.append(f"| {c} ({PROFILES[c].label}) | {n} | {t['W']} | {t['K']} | {t['M']} | {t['F']} | {t['ja']} | {t['deels']} | {t['nee']} |")
    out.append("")
    for c in cars:
        if audit[c].get("incomplete"):
            out.append(f"> **{c} is niet volledig gemeten** ({audit[c]['incomplete'][:160]}). Wat niet gemeten is staat als `-`.\n")
    for cid, items in cat_rows.items():
        out.append(f"### {category_label(cid)}\n\n{head}\n" + "\n".join(items) + "\n")
    out.append("## Oordeel en werkelijkheid liepen niet gelijk\n")
    out.append("\n".join(f"- {m}" for m in sorted(set(mismatches))) if mismatches else "Geen enkele keer: waar het oordeel ja zei kwam alles binnen, en waar het nee zei reageerde het script niet.")
    out.append("\n")
    block = "\n".join(out)
    start, end = "<!-- matrix:start -->", "<!-- matrix:end -->"
    old = dest.read_text(encoding="utf-8") if dest.exists() else ""
    if start in old and end in old:
        dest.write_text(old.split(start)[0] + start + "\n" + block + "\n" + end + old.split(end, 1)[1], encoding="utf-8")
    else:
        dest.write_text(old + "\n" + start + "\n" + block + "\n" + end + "\n", encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="/tmp/audit.json")
    ap.add_argument("--seconds", type=int, default=35, help="observation time per group of scripts (shortened to fit --car-limit)")
    ap.add_argument("--car-limit", type=int, default=1500, help="hard time limit per car in seconds (startup, scan and all groups)")
    ap.add_argument("--cars", default=",".join(CARS), help="comma separated; they run one at a time, in this order")
    ap.add_argument("--only", default="", help="only these script ids")
    ap.add_argument("--batch", type=int, default=8)
    ap.add_argument("--docs", default="", help="write the matrix (markdown) from --from instead of running")
    ap.add_argument("--from", dest="src", default="")
    a = ap.parse_args()
    if a.docs:
        render_docs(json.loads(Path(a.src or a.out).read_text()), Path(a.docs))
        print("written", a.docs)
        return
    cars = [c for c in a.cars.split(",") if c]
    bad = [c for c in cars if c not in CARS]
    if bad:
        sys.exit(f"unknown car(s): {', '.join(bad)} (choose from {', '.join(CARS)})")
    only = {x for x in a.only.split(",") if x} or None
    atexit.register(_stop_all)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: (_stop_all(), os._exit(1)))
    results: dict = {}
    dest = Path(a.out)
    try:
        for c in cars:
            t = time.time()
            results[c] = run_car(c, a.seconds, only, a.batch, a.car_limit)
            dest.write_text(json.dumps(results, indent=1, ensure_ascii=False))  # after every car: a killed run keeps what it has
            print(f"{c}: {results[c]['measured']} scripts in {round(time.time() - t)} s"
                  + (f", INCOMPLETE ({results[c]['incomplete'][:120]})" if results[c].get("incomplete") else ""), flush=True)
    finally:
        _stop_all()
    print("written", a.out)


if __name__ == "__main__":
    main()
