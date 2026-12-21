#!/usr/bin/env python3
"""Prove that the AutoCAN package installs and starts on its own, without this checkout.

    python scripts/controleer-pakket.py [--keep] [--python PYTHON]

What it does, for real (a temp folder, nothing in the checkout changes):
  1. copies the project (no .venv, no tests, no caches) and builds a wheel from the copy;
  2. checks that every data file below autocan/ (web UI, recipes, scripts, DBC, DTC/OBDb data, sim) is inside the wheel and that nothing
     from tests/ or a cache folder slipped in;
  3. makes a clean virtual environment, installs ONLY that wheel (all dependencies come from the declared list in pyproject.toml);
  4. starts `python -m autocan --sim` from another folder (so the checkout cannot be imported by accident) with its own AUTOCAN_HOME and
     a free port, and checks over HTTP: the page, the JavaScript, the state, the vehicle data, a recipe and a library script.
Prints `PAKKET OK` and returns 0 when everything holds; otherwise says what is wrong and returns 1. Needs internet (to download the
dependencies) and either `python -m build` or `uv`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"__pycache__", ".git", ".venv", "build", "dist", ".pytest_cache"}
SKIP_SUFFIX = {".pyc", ".pyo"}
SKIP_NAMES = {".DS_Store"}


def say(msg: str) -> None:
    print(msg, flush=True)


def project_files() -> list[Path]:
    """Every file below autocan/ that belongs in the wheel."""
    out = []
    for p in sorted((ROOT / "autocan").rglob("*")):
        if p.is_file() and not (set(p.relative_to(ROOT).parts) & SKIP_DIRS) and p.suffix not in SKIP_SUFFIX and p.name not in SKIP_NAMES:
            out.append(p.relative_to(ROOT))
    return out


def copy_project(dest: Path) -> None:
    for name in ("pyproject.toml", "README.md"):
        shutil.copy2(ROOT / name, dest / name)
    for rel in project_files():
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, dest / rel)


def build_wheel(src: Path, out: Path, python: str) -> Path:
    attempts = []
    if subprocess.run([python, "-c", "import build"], capture_output=True).returncode == 0:
        attempts.append([python, "-m", "build", "--wheel", "--outdir", str(out), str(src)])
    if shutil.which("uv"):
        attempts.append(["uv", "build", "--wheel", "--out-dir", str(out), str(src)])
    if not attempts:
        raise SystemExit("Geen bouwgereedschap: installeer 'build' (pip install build) of 'uv'.")
    last = ""
    for cmd in attempts:
        res = subprocess.run(cmd, capture_output=True, text=True, cwd=str(src))
        wheels = sorted(out.glob("*.whl"))
        if res.returncode == 0 and wheels:
            return wheels[-1]
        last = (res.stderr or res.stdout)[-1500:]
    raise SystemExit("De wheel bouwen mislukte:\n" + last)


def check_wheel(wheel: Path) -> list[str]:
    problems = []
    with zipfile.ZipFile(wheel) as z:
        names = set(z.namelist())
    want = {p.as_posix() for p in project_files()}
    missing = sorted(want - names)
    if missing:
        problems.append(f"{len(missing)} bestand(en) ontbreken in de wheel, bv. {missing[:5]}")
    stray = sorted(n for n in names if n.startswith(("tests/", "docs/", "install/", "scripts/")) or "__pycache__" in n or n.endswith((".pyc", ".DS_Store")))
    if stray:
        problems.append(f"onverwachte bestanden in de wheel: {stray[:5]}")
    for must in ("autocan/web/index.html", "autocan/web/js/screens/start.js", "autocan/web/vendor/preact.module.js",
                 "autocan/sim/registry.py", "autocan/server/app.py"):
        if must not in names:
            problems.append(f"{must} ontbreekt")
    say(f"      wheel: {len(names)} bestanden, {len(want)} verwacht uit autocan/")
    return problems


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(base: str, path: str, timeout: float = 10.0) -> tuple[int, bytes]:
    try:
        with urllib.request.urlopen(base + path, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def venv_python(venv: Path) -> str:
    return str(venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--keep", action="store_true", help="de tijdelijke map niet opruimen (om te kijken)")
    ap.add_argument("--python", default=sys.executable, help="de Python waarmee de testomgeving wordt gemaakt (3.11 of nieuwer)")
    args = ap.parse_args(argv)
    os.environ.pop("PYTHONPATH", None)          # a developer's search path would load the source folder instead of the installed wheel
    tmp = Path(tempfile.mkdtemp(prefix="autocan-pakket-"))
    problems: list[str] = []
    proc = None
    try:
        say(f"[1/4] project kopieren en wheel bouwen in {tmp}")
        src, out = tmp / "src", tmp / "dist"
        src.mkdir(), out.mkdir()
        copy_project(src)
        wheel = build_wheel(src, out, args.python)
        say(f"      {wheel.name} ({wheel.stat().st_size // 1024} kB)")
        say("[2/4] inhoud van de wheel controleren")
        problems += check_wheel(wheel)
        say("[3/4] schone omgeving maken en de wheel + het Rust-onderdeel native/ installeren (internet en Rust nodig)")
        venv = tmp / "venv"
        subprocess.run([args.python, "-m", "venv", str(venv)], check=True, capture_output=True)
        py = venv_python(venv)
        res = subprocess.run([py, "-m", "pip", "install", "--disable-pip-version-check", "--prefer-binary", str(wheel), str(ROOT / "native")], capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit("Installeren mislukte:\n" + (res.stderr or res.stdout)[-2000:])
        where = subprocess.run([py, "-c", "import autocan,sys;print(autocan.__file__)"], capture_output=True, text=True, cwd=str(tmp)).stdout.strip()
        if "site-packages" not in where:
            problems.append(f"autocan wordt niet uit de geinstalleerde wheel geladen maar uit {where}")
        say(f"      geladen uit {where}")
        say("[4/4] AutoCAN starten vanuit een andere map en over HTTP controleren")
        home, work, port = tmp / "home", tmp / "work", free_port()
        home.mkdir(), work.mkdir()
        log = open(tmp / "server.log", "w")
        proc = subprocess.Popen([py, "-m", "autocan", "--sim", "--no-browser", "--port", str(port)], cwd=str(work), stdout=log, stderr=subprocess.STDOUT,
                                env={**os.environ, "AUTOCAN_HOME": str(home), "PYTHONUTF8": "1"})
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 60
        state = None
        while time.time() < deadline:
            if proc.poll() is not None:
                raise SystemExit("AutoCAN stopte meteen:\n" + (tmp / "server.log").read_text()[-2000:])
            try:
                code, body = http(base, "/api/state", 3)
                if code == 200:
                    state = json.loads(body)
                    if state["conn"]["state"] == "connected":
                        break
            except (urllib.error.URLError, OSError, ValueError):
                pass
            time.sleep(0.5)
        if not state or state["conn"]["state"] != "connected":
            raise SystemExit("AutoCAN werd niet klaar met --sim:\n" + (tmp / "server.log").read_text()[-2000:])
        checks = {
            "/": (200, b"<title>"), "/js/screens/start.js": (200, b"StartGuide"), "/js/screens/connect.js": (200, b"GuideFold"),
            "/vendor/preact.module.js": (200, b""), "/manifest.webmanifest": (200, b"AutoCAN"),
        }
        for path, (want, needle) in checks.items():
            code, body = http(base, path)
            if code != want or needle not in body:
                problems.append(f"GET {path} gaf {code}" + ("" if code != want else f" zonder {needle!r}"))
        for path, key in (("/api/scripts/library", "items"), ("/api/dbc", None), ("/api/attribution", None)):
            code, body = http(base, path)
            if code != 200:
                problems.append(f"GET {path} gaf {code}: {body[:120]!r}")
                continue
            data = json.loads(body)
            if key and not data.get(key):
                problems.append(f"GET {path} gaf een lege lijst: de gegevensbestanden zitten niet in het pakket")
            say(f"      {path}: {len(data.get(key, [])) if key else 'ok'}{' items' if key else ''}")
        # data that only a scanned car reaches over HTTP: ask the installed package itself (recipes, DBC catalogue, DTC packs)
        probe = ("import json;from autocan.functions import recipes as rc;from autocan.vehicles import dbcs;"
                 "r=rc.load_all(None);print(json.dumps({'recipes':len(r['items']),'errors':r['errors'],'dbc':len(dbcs.catalog())}))")
        res = subprocess.run([py, "-c", probe], capture_output=True, text=True, cwd=str(work), env={**os.environ, "AUTOCAN_HOME": str(home)})
        try:
            got = json.loads(res.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            got = {}
            problems.append("de gegevens in het pakket zijn niet te lezen: " + (res.stderr or res.stdout)[-300:])
        want = len(list((ROOT / "autocan" / "functions" / "recipes").glob("*.json")))
        say(f"      in het pakket: {got.get('recipes')} functie-recepten, {got.get('dbc')} DBC-bestanden")
        if got and (not got.get("recipes") or got.get("errors") or not got.get("dbc")):
            problems.append(f"recepten of DBC-bestanden ontbreken of zijn stuk: {got} (recept-bestanden in de bron: {want})")
        say(f"      state: {state['conn']['adapter']['name']}, dev_tools={state.get('dev_tools')}")
        if state.get("dev_tools") is not True:
            problems.append("--sim zet state.dev_tools niet aan")
        log.flush()
        if "Traceback" in (tmp / "server.log").read_text():
            problems.append("Traceback in het logboek van de server")
    except SystemExit as e:
        problems.append(str(e))
    finally:
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
        if args.keep:
            say(f"(bewaard: {tmp})")
        else:
            shutil.rmtree(tmp, ignore_errors=True)
    if problems:
        say("")
        say("PAKKET NIET OK:")
        for p in problems:
            say(f"  - {p}")
        return 1
    say("PAKKET OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
