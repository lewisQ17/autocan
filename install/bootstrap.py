#!/usr/bin/env python3
"""AutoCAN first start: find a suitable Python, make an own environment, install the dependencies, start AutoCAN.

The double-click files in the AutoCAN folder (start.command, start.bat, start.sh and the start-telefoon ones) only look for *a*
Python and hand over to this file. Everything that can go wrong (no Python, a too old Python, no internet, a read-only folder, a
port that is taken) is handled here, in plain Dutch, so there is one place to test.

    python install/bootstrap.py [--check] [--lan] [--no-browser] [--port 8743] ...   (unknown options go to AutoCAN)

--check does everything except starting AutoCAN (used by the tests and by `scripts/controleer-pakket.py`).
Standard library only; the syntax is kept simple so any Python from 3.8 can run this file (AutoCAN itself needs 3.11).

Environment (for testing; a normal user never sets these):
  AUTOCAN_MIN_PYTHON   e.g. "3.99": pretend AutoCAN needs this version (exercises the "Python is too old" message for real)
  AUTOCAN_VENV         put the environment in this folder instead of <AutoCAN folder>/.venv
  AUTOCAN_INSTALL_LOG  write the install log here
"""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
NATIVE_DIR = os.path.join(ROOT, "native")
RUSTUP_URL = "https://rustup.rs"
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
MIN_PYTHON = (3, 11)
PREFERRED_MINORS = (12, 13, 11, 14)         # wheels exist for all dependencies on these; newer Pythons come last
STAMP_NAME = ".autocan-install.json"
DEFAULT_PORT = 8742
EXIT_OK, EXIT_PROBLEM, EXIT_CRASH = 0, 2, 1

# What the person sees. Plain Dutch, no jargon.
PYTHON_URL = "https://www.python.org/downloads/"


def say(text: str = "") -> None:
    print(text, flush=True)


def step(n: int, total: int, text: str) -> None:
    say(f"[{n}/{total}] {text}")


def problem(title: str, lines) -> int:
    """Print a clear problem block and return the 'problem' exit code (the wrapper then waits for a key press)."""
    say()
    say("-" * 64)
    say(f"  AutoCAN kan nog niet starten: {title}")
    say("-" * 64)
    for ln in lines:
        say(f"  {ln}" if ln else "")
    say()
    return EXIT_PROBLEM


def min_python() -> tuple:
    raw = os.environ.get("AUTOCAN_MIN_PYTHON", "").strip()
    if raw:
        try:
            parts = tuple(int(x) for x in raw.split(".")[:2])
            if len(parts) == 2:
                return parts
        except ValueError:
            pass
    return MIN_PYTHON


def vtext(v) -> str:
    return ".".join(str(x) for x in v)


# ----------------------------------------------------------------- finding a Python
_PROBE = (
    "import sys\n"
    "try:\n"
    "    import venv, ensurepip\n"
    "    ok = 1\n"
    "except Exception:\n"
    "    ok = 0\n"
    "print(sys.version_info[0], sys.version_info[1], sys.version_info[2], ok)\n"
)


def probe(cmd) -> dict | None:
    """Run `cmd -c <probe>`; None when it does not run (a Windows Store stub, a broken link, a hung program)."""
    try:
        res = subprocess.run(list(cmd) + ["-c", _PROBE], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    try:
        major, minor, micro, ok = (int(x) for x in res.stdout.split()[-4:])
    except ValueError:
        return None
    return {"cmd": list(cmd), "version": (major, minor, micro), "venv_ok": bool(ok)}


def candidate_commands() -> list:
    """Every way to start a Python on this computer, most likely first. Duplicates are fine; probing removes them."""
    out = []

    def add(*cmd):
        if cmd and list(cmd) not in out:
            out.append(list(cmd))

    add(sys.executable)
    names = ["python3.12", "python3.13", "python3.11", "python3.14", "python3.15", "python3", "python"]
    for name in names:
        p = shutil.which(name)
        if p:
            add(p)
    if IS_WINDOWS:
        py = shutil.which("py")
        if py:
            try:
                res = subprocess.run([py, "-0p"], capture_output=True, text=True, timeout=20)
                for line in res.stdout.splitlines():
                    m = re.search(r"([A-Za-z]:\\.*python[w]?\.exe)\s*$", line.strip(), re.I)
                    if m:
                        add(m.group(1))
            except (OSError, subprocess.SubprocessError):
                pass
            for minor in (12, 13, 11, 14):
                add(py, f"-3.{minor}")
        roots = [os.environ.get("LOCALAPPDATA", ""), os.environ.get("ProgramFiles", ""), "C:\\"]
        for r in roots:
            if r:
                for pat in ("Programs\\Python\\Python3*\\python.exe", "Python3*\\python.exe"):
                    for p in sorted(glob.glob(os.path.join(r, pat)), reverse=True):
                        add(p)
    else:
        patterns = [
            "/Library/Frameworks/Python.framework/Versions/3.*/bin/python3",
            "/opt/homebrew/bin/python3*", "/usr/local/bin/python3*", "/usr/bin/python3*",
            os.path.expanduser("~/.local/share/uv/python/*/bin/python3"),
            os.path.expanduser("~/.pyenv/versions/*/bin/python3"),
        ]
        for pat in patterns:
            for p in sorted(glob.glob(pat), reverse=True):
                if re.search(r"python3(\.\d+)?$", p):
                    add(p)
    return out


def rank(minor: int) -> int:
    return PREFERRED_MINORS.index(minor) if minor in PREFERRED_MINORS else 100 + minor


def find_pythons(commands=None, prober=probe) -> list:
    """Probe the candidates; one entry per distinct Python (by version + resolved path). Best choice first among the suitable ones."""
    found, seen = [], set()
    for cmd in (candidate_commands() if commands is None else commands):
        info = prober(cmd)
        if not info:
            continue
        key = (info["version"], os.path.realpath(cmd[0]) if os.path.exists(cmd[0]) else cmd[0])
        if key in seen:
            continue
        seen.add(key)
        found.append(info)
    return found


def choose_python(found, minimum) -> dict | None:
    good = [f for f in found if f["version"][:2] >= minimum and f["venv_ok"]]
    good.sort(key=lambda f: (rank(f["version"][1]), -f["version"][2]))
    return good[0] if good else None


def explain_no_python(found, minimum) -> int:
    need = vtext(minimum)
    new_enough = [f for f in found if f["version"][:2] >= minimum]
    if new_enough and not any(f["venv_ok"] for f in new_enough):
        lines = ["Je computer heeft wel Python, maar zonder het onderdeel om een eigen omgeving te maken.", ""]
        if sys.platform.startswith("linux"):
            lines += ["Op Ubuntu, Debian en Raspberry Pi OS los je dat zo op (typ dit in een terminal):",
                      "    sudo apt install python3-venv", "Dubbelklik daarna opnieuw op start.sh."]
        else:
            lines += [f"Installeer Python opnieuw vanaf {PYTHON_URL} en laat alle onderdelen aangevinkt."]
        return problem("Python mist een onderdeel", lines)
    lines = []
    if found:
        lines.append("Wat we op je computer vonden: " + ", ".join(f"Python {vtext(f['version'][:3])}" for f in found) + ".")
        lines.append(f"AutoCAN heeft Python {need} of nieuwer nodig. Je Python is te oud.")
    else:
        lines.append(f"Er staat geen Python op je computer. AutoCAN heeft Python {need} of nieuwer nodig.")
    lines.append("")
    if IS_WINDOWS:
        lines += ["Zo los je het op:",
                  f"  1. Ga naar {PYTHON_URL} en download de nieuwste Python voor Windows.",
                  "  2. Open het bestand. Vink onderaan 'Add python.exe to PATH' aan en klik op 'Install Now'.",
                  "  3. Dubbelklik daarna opnieuw op start.bat."]
    elif IS_MAC:
        lines += ["Zo los je het op:",
                  f"  1. Ga naar {PYTHON_URL} en download de nieuwste Python voor macOS.",
                  "  2. Open het bestand en klik overal op 'Ga verder' tot het klaar is.",
                  "  3. Dubbelklik daarna opnieuw op start.command."]
    else:
        lines += ["Zo los je het op (typ dit in een terminal):",
                  "  Ubuntu, Debian, Raspberry Pi OS:  sudo apt install python3 python3-venv",
                  "  Fedora:                           sudo dnf install python3",
                  "Dubbelklik daarna opnieuw op start.sh."]
    lines += ["", "Je gegevens en instellingen gaan hierdoor niet verloren."]
    return problem("er is geen geschikte Python", lines)


# ----------------------------------------------------------------- the environment
def venv_dir() -> str:
    env = os.environ.get("AUTOCAN_VENV", "").strip()
    if env:
        return os.path.abspath(env)
    if os.access(ROOT, os.W_OK):
        return os.path.join(ROOT, ".venv")
    # the folder is read-only (opened from a disk image or a zip preview): keep the environment with the user's own data
    return os.path.join(data_home(), "venv")


def data_home() -> str:
    return os.path.abspath(os.environ.get("AUTOCAN_HOME") or os.path.join(os.path.expanduser("~"), ".autocan"))


def venv_python(venv: str) -> str:
    return os.path.join(venv, "Scripts", "python.exe") if IS_WINDOWS else os.path.join(venv, "bin", "python")


def read_dependencies(py_cmd) -> list:
    """The dependencies declared in pyproject.toml, read by the chosen Python (3.11 has tomllib)."""
    code = ("import tomllib, json, sys\n"
            "with open(sys.argv[1], 'rb') as f:\n"
            "    print(json.dumps(tomllib.load(f)['project']['dependencies']))\n")
    res = subprocess.run(list(py_cmd) + ["-c", code, os.path.join(ROOT, "pyproject.toml")], capture_output=True, text=True, timeout=60)
    if res.returncode != 0:
        raise RuntimeError("pyproject.toml lezen mislukte: " + (res.stderr or res.stdout).strip()[-300:])
    deps = json.loads(res.stdout)
    if os.path.isfile(os.path.join(NATIVE_DIR, "pyproject.toml")):
        deps.append(NATIVE_DIR)   # the Rust extension next to the package: pip builds it from this folder (needs a Rust toolchain)
    return deps


def dist_names(deps) -> list:
    return ["autocan-native" if os.path.isdir(d) else re.split(r"[<>=!~\s\[;(]", d.strip(), maxsplit=1)[0] for d in deps]


def venv_state(venv: str, deps, minimum) -> str:
    """'ok' (ready to start), 'install' (venv fine, packages missing/changed), 'broken' (recreate)."""
    py = venv_python(venv)
    if not os.path.exists(py):
        return "none"
    info = probe([py])
    if not info or info["version"][:2] < minimum:
        return "broken"
    try:
        with open(os.path.join(venv, STAMP_NAME), encoding="utf-8") as f:
            stamp = json.load(f)
    except (OSError, ValueError):
        return "install"
    if stamp.get("deps") != list(deps) or stamp.get("python") != vtext(info["version"][:3]):
        return "install"
    code = "from importlib.metadata import version\n[version(n) for n in %r]\n" % (dist_names(deps),)
    res = subprocess.run([py, "-c", code], capture_output=True, text=True, timeout=60)
    return "ok" if res.returncode == 0 else "install"


def make_venv(py_cmd, venv: str) -> int | None:
    """Create the environment. Returns None on success, else an exit code after printing the problem."""
    if os.path.isdir(venv) and os.listdir(venv):
        # only ever delete something that is an AutoCAN/Python environment (it has a pyvenv.cfg): AUTOCAN_VENV may point at
        # a folder with the person's own files, and those must never be removed
        if not os.path.exists(os.path.join(venv, "pyvenv.cfg")):
            return problem("die map is geen AutoCAN-omgeving", [
                f"De map {venv} bevat bestanden die niet van AutoCAN zijn, dus AutoCAN raakt ze niet aan.",
                "Kies een lege of nieuwe map in AUTOCAN_VENV (of haal die instelling weg) en dubbelklik opnieuw.",
                "Er is niets verwijderd."])
        shutil.rmtree(venv, ignore_errors=True)
    elif os.path.exists(venv) and not os.path.isdir(venv):
        return problem("die plek is geen map", [f"{venv} is een bestand. Kies een andere plek in AUTOCAN_VENV.", "Er is niets verwijderd."])
    try:
        os.makedirs(os.path.dirname(venv) or ".", exist_ok=True)
    except OSError as e:
        return problem("AutoCAN kan hier geen map aanmaken", [
            "Deze map is alleen-lezen of je hebt er geen rechten.",
            "Sleep de hele AutoCAN-map naar je Bureaublad of naar Documenten en dubbelklik daar opnieuw.", "", f"(technisch: {e})"])
    res = subprocess.run(list(py_cmd) + ["-m", "venv", venv], capture_output=True, text=True)
    if res.returncode != 0:
        tail = (res.stderr or res.stdout).strip()[-400:]
        lines = ["De eigen omgeving voor AutoCAN kon niet worden aangemaakt."]
        if "ensurepip" in tail or "python3-venv" in tail:
            lines += ["Op Ubuntu, Debian en Raspberry Pi OS ontbreekt dan een onderdeel. Typ in een terminal:",
                      "    sudo apt install python3-venv", "Dubbelklik daarna opnieuw op start.sh."]
        else:
            lines += ["Sleep de AutoCAN-map naar je Bureaublad of Documenten en probeer opnieuw."]
        lines += ["", "Technische melding:", tail]
        return problem("de omgeving maken mislukte", lines)
    return None


def index_url() -> str:
    return (os.environ.get("PIP_INDEX_URL") or "https://pypi.org/simple/").rstrip("/") + "/"


def internet_works(url: str | None = None, timeout: float = 8.0) -> bool:
    """Can we reach the package server pip would use? Honours HTTPS_PROXY like pip does."""
    try:
        with urllib.request.urlopen(urllib.request.Request(url or index_url(), method="HEAD"), timeout=timeout):
            return True
    except urllib.error.HTTPError:
        return True                      # the server answered (any status): the network is fine
    except urllib.error.URLError as e:
        # A certificate problem means we DID reach the server (python.org's macOS Python has no root certificates until
        # "Install Certificates.command" ran). The network is fine; the install log then explains the real problem.
        return isinstance(e.reason, ssl.SSLError)
    except ssl.SSLError:
        return True
    except Exception:                    # noqa: BLE001 - DNS, refused, timeout, proxy, TLS: all mean "cannot download"
        return False


def install_log_path() -> str:
    p = os.environ.get("AUTOCAN_INSTALL_LOG", "").strip()
    if p:
        return os.path.abspath(p)
    try:
        os.makedirs(data_home(), exist_ok=True)
        return os.path.join(data_home(), "install.log")
    except OSError:
        return os.path.join(os.path.abspath(os.environ.get("TMPDIR") or os.environ.get("TEMP") or "/tmp"), "autocan-install.log")


def run_with_progress(cmd, log_path: str, label: str, env=None) -> int:
    """Run a quiet command, write everything to the log, show a sign of life every few seconds."""
    with open(log_path, "a", encoding="utf-8", errors="replace") as log:
        log.write("\n$ " + " ".join(cmd) + "\n")
        log.flush()
        proc = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=ROOT)
        t0, tty = time.time(), sys.stdout.isatty()
        last = 0.0
        while True:
            try:
                rc = proc.wait(timeout=1.0)
                break
            except subprocess.TimeoutExpired:
                waited = time.time() - t0
                if tty:
                    print(f"\r      {label} … {int(waited)} s", end="", flush=True)
                elif waited - last >= 15:
                    say(f"      {label} … {int(waited)} s")
                    last = waited
            except KeyboardInterrupt:
                proc.terminate()
                raise
        if tty:
            print("\r" + " " * 60 + "\r", end="", flush=True)
    return rc


def log_tail(path: str, n: int = 12) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = [ln.rstrip() for ln in f.read().splitlines() if ln.strip()]
    except OSError:
        return ""
    return "\n".join("    " + ln for ln in lines[-n:])


def explain_install_failure(log_path: str, offline_tried: bool) -> int:
    tail_all = ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            tail_all = f.read()[-6000:]
    except OSError:
        pass
    tail = log_tail(log_path)
    if not internet_works():
        lines = ["De eerste keer moet AutoCAN een paar onderdelen downloaden (ongeveer 10 tot 20 megabyte), en dat lukt nu niet:",
                 "je computer bereikt de downloadserver niet. Er is waarschijnlijk geen internet.", "",
                 "Zo los je het op:",
                 "  1. Maak verbinding met internet (thuis-wifi is goed genoeg).",
                 "  2. Dubbelklik opnieuw op het startbestand. Het gaat verder waar het stopte.", "",
                 "Daarna heb je internet niet meer nodig, ook niet in de auto.",
                 "Zonder internet kan ook: zie 'Zonder internet installeren' in docs/START.md."]
        return problem("geen internet", lines)
    if re.search(r"CERTIFICATE_VERIFY_FAILED|SSLError|certificate", tail_all, re.I):
        lines = ["Internet werkt, maar je netwerk laat de beveiligde verbinding niet door (een werk- of schoolnetwerk doet dat soms).",
                 "Probeer het op een ander netwerk, bijvoorbeeld de hotspot van je telefoon, en dubbelklik dan opnieuw."]
        return problem("beveiligde verbinding geweigerd", lines + ["", "Technische melding:", tail])
    if re.search(r"cargo metadata|Cargo, the Rust package manager|can't find Rust|rustc|\bcargo\b", tail_all):
        lines = ["AutoCAN heeft één klein onderdeel dat in Rust geschreven is (de map native/), en dat moet op jouw computer gebouwd worden.",
                 f"Daarvoor is Rust nodig. Installeer het gratis vanaf {RUSTUP_URL} (kies de standaardinstellingen), sluit het venster en dubbelklik opnieuw.",
                 "", "Technische melding:", tail]
        return problem("Rust ontbreekt", lines)
    if re.search(r"No matching distribution|Could not find a version|Failed building wheel|error: subprocess-exited|Microsoft Visual C\+\+", tail_all):
        lines = [f"Voor je versie van Python (de nieuwste is niet altijd de beste) bestaan niet alle onderdelen kant-en-klaar.",
                 "Installeer Python 3.12 vanaf " + PYTHON_URL + " (kies daar 'Looking for a specific release') en dubbelklik opnieuw.",
                 "", "Technische melding:", tail]
        return problem("een onderdeel past niet bij deze Python", lines)
    lines = ["Het installeren van de onderdelen mislukte. Dubbelklik nog eens; blijft het mislukken, stuur dan het logboek door", f"aan degene die je AutoCAN gaf: {log_path}", "", "Laatste regels van het logboek:", tail]
    return problem("installeren mislukt", lines)


def wheelhouse() -> str | None:
    d = os.path.join(HERE, "wheels")
    return d if glob.glob(os.path.join(d, "*.whl")) else None


def install_dependencies(venv: str, deps, log_path: str) -> int | None:
    py = venv_python(venv)
    base = [py, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--prefer-binary"]
    offline_tried = False
    wh = wheelhouse()
    if wh:
        say("      Onderdelen uit de map install/wheels gebruiken (geen internet nodig)…")
        offline_tried = True
        # a wheel of the Rust part in the wheelhouse is installed by name; without one pip would have to build native/ (needs Rust and internet)
        names = ["autocan-native" if os.path.isdir(d) and glob.glob(os.path.join(wh, "autocan_native-*.whl")) else d for d in deps]
        if run_with_progress(base + ["--no-index", "--find-links", wh] + names, log_path, "installeren") == 0:
            return None
        say("      Dat lukte niet helemaal; ik probeer het via internet.")
    say("      Onderdelen downloaden en installeren. Dit duurt de eerste keer 1 tot 3 minuten.")
    if run_with_progress(base + list(deps), log_path, "installeren") != 0:
        return explain_install_failure(log_path, offline_tried)
    return None


def write_stamp(venv: str, deps) -> None:
    info = probe([venv_python(venv)]) or {"version": (0, 0, 0)}
    with open(os.path.join(venv, STAMP_NAME), "w", encoding="utf-8") as f:
        json.dump({"deps": list(deps), "python": vtext(info["version"][:3])}, f)


# ----------------------------------------------------------------- starting
def port_from(args) -> int:
    for i, a in enumerate(args):
        if a == "--port" and i + 1 < len(args):
            try:
                return int(args[i + 1])
            except ValueError:
                return DEFAULT_PORT
        if a.startswith("--port="):
            try:
                return int(a.split("=", 1)[1])
            except ValueError:
                return DEFAULT_PORT
    return DEFAULT_PORT


def autocan_already_running(port: int) -> bool:
    """True when AutoCAN answers on this port (a second double-click must open the browser, not fail)."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2.5) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
            return isinstance(data, dict) and "conn" in data
    except Exception:                    # noqa: BLE001
        return False


def start_autocan(venv: str, args) -> int:
    port = port_from(args)
    if autocan_already_running(port):
        url = f"http://127.0.0.1:{port}/"
        say(f"AutoCAN draait al op {url}. Ik open het venster voor je.")
        if "--no-browser" not in args:
            webbrowser.open(url)
        return EXIT_OK
    say()
    say("AutoCAN start. Je browser opent zo meteen vanzelf.")
    say(f"Lukt dat niet, typ dan zelf dit adres in je browser: http://127.0.0.1:{port}/")
    say("Laat dit venster open zolang je AutoCAN gebruikt. Sluit het venster (of druk Ctrl+C) om te stoppen.")
    say("Let op: AutoCAN is nog nooit op een echte auto getest. Het leest alleen en zet standaard niets aan je auto om.")
    say()
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    cmd = [venv_python(venv), "-m", "autocan"] + list(args)
    proc = subprocess.Popen(cmd, cwd=ROOT, env=env)
    while True:
        try:
            rc = proc.wait()
            break
        except KeyboardInterrupt:        # Ctrl+C reached us as well as AutoCAN: give it time to close the adapter properly
            try:
                rc = proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.terminate()
                rc = proc.wait()
            break
    if rc in (0, -2, 130, 3221225786):   # clean stop, SIGINT, Ctrl+C on Windows
        return EXIT_OK
    say()
    say(f"AutoCAN stopte onverwacht (code {rc}). Lees de meldingen hierboven. Dubbelklik opnieuw om het nog eens te proberen.")
    return EXIT_CRASH


def prepare(check_only: bool = False) -> tuple:
    """Steps 1-3. Returns (exit_code_or_None, venv)."""
    minimum = min_python()
    if not (os.path.isdir(os.path.join(ROOT, "autocan")) and os.path.isfile(os.path.join(ROOT, "pyproject.toml"))):
        return problem("dit bestand staat niet in de AutoCAN-map", [
            "Pak het zip-bestand eerst helemaal uit en dubbelklik dan op het startbestand in de uitgepakte map.",
            "Sleep het startbestand niet los uit de map."]), None
    venv = venv_dir()
    total = 3
    step(1, total, "Python zoeken…")
    found = find_pythons()
    chosen = choose_python(found, minimum)
    if not chosen:
        return explain_no_python(found, minimum), None
    say(f"      Python {vtext(chosen['version'][:3])} gevonden.")
    try:
        deps = read_dependencies(chosen["cmd"])
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as e:
        return problem("de lijst met onderdelen is onleesbaar", [str(e)]), None
    step(2, total, "Eigen omgeving klaarzetten…")
    state = venv_state(venv, deps, minimum)
    if state == "ok":
        say("      Al klaar.")
    else:
        if state in ("none", "broken"):
            if state == "broken":
                say("      De oude omgeving werkt niet meer (map verplaatst, of Python vervangen). Ik maak hem opnieuw.")
            rc = make_venv(chosen["cmd"], venv)
            if rc is not None:
                return rc, None
        step(3, total, "Onderdelen installeren…")
        log = install_log_path()
        rc = install_dependencies(venv, deps, log)
        if rc is not None:
            return rc, None
        write_stamp(venv, deps)
        say("      Klaar. Dit hoeft maar één keer.")
    return None, venv


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")      # Windows consoles
    except (AttributeError, ValueError):
        pass
    args = list(sys.argv[1:] if argv is None else argv)
    check_only = "--check" in args
    args = [a for a in args if a != "--check"]
    say()
    say("AutoCAN")
    say("=======")
    try:
        rc, venv = prepare(check_only)
        if rc is not None:
            return rc
        if check_only:
            say("CHECK OK " + venv_python(venv))
            return EXIT_OK
        return start_autocan(venv, args)
    except KeyboardInterrupt:
        say()
        say("Gestopt. Dubbelklik opnieuw om verder te gaan.")
        return EXIT_PROBLEM


if __name__ == "__main__":
    sys.exit(main())
