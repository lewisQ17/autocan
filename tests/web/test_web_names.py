"""Stap 0 + M12 of docs/research/samenvoegplan.md: one name per thing in everything a person reads.

Static: it scans the app's visible text sources (autocan/web JS incl. the demo backend, and the Python texts that reach the screen) for the
words that were retired. Comment-only lines and search `keywords:` (synonyms nobody sees) are ignored, "stekker" alone is allowed
(it also means the plug on a sensor, which is a different thing) and "Schrijfdiensten" stays as a technical word in Expert.
"""
from __future__ import annotations

import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "autocan"
WEB = ROOT / "web"

# retired word -> why. Case-insensitive unless marked (cs).
RETIRED = {
    r"\bdongle": "adapter",
    r"OBD-stekker|diagnosestekker|namaakstekker": "OBD-poort / adapter",
    r"\bCAN-interface": "adapter",
    r"Verbindingsdokter": "Adapter testen",
    r"Volledige scan|Start scan": "Scan / Diepe scan",
    r"Readiness-tests|Readiness lezen": "Keuringstests",
    r"Zelftests van de (auto|motorcomputer)|zelftests van de motorcomputer": "Keuringstests / Zelftests motor",
    r"Boordnet|Accuspanning|accuspanning": "Accu",
    r"Spanning regeleenheid|Spanning boordnet": "Accu",
    r"regeleenhe|Regeleenhe": "modules",
    r"Regelpakket|Regelsysteem": "Scriptpakket",
    r"(?<!auto)Pakket laden": "Autopakket laden",
    r"^Uitleg bekijken$": "Foutcodes",
    r"bij Live\b|in Live\b": "bij Alle waarden",
    r"Motorstoringslampje|motorstoringslampje|\(MIL\)|oranje motortje": "motorlampje (alleen de Woordenlijst legt het symbool uit)",
    r"Ritten automatisch opnemen|Elke rit opnemen|Ritgegevens vastleggen": "bijhouden",
    r"Instellingen in de auto laten wijzigen|Schrijfdiensten toestaan": "Wijzigen in de auto toestaan",
    r"Wat scripts deden": "Uitgevoerd",
    r"kan ik doorrijden": "Kan ik rijden?",
    r'"naam": "Zelftests"': "Keuringstests",
}


def _sources() -> list[Path]:
    out = [p for p in WEB.glob("**/*.js") if "vendor" not in p.parts]
    out += [p for p in ROOT.glob("**/*.py") if "__pycache__" not in p.parts and "sim" not in p.parts]
    return sorted(out)


def _visible_lines(p: Path):
    in_doc = False
    for n, line in enumerate(p.read_text().split("\n"), 1):
        s = line.strip()
        if p.suffix == ".py" and s.count('"""') % 2 == 1:                  # docstring open/close lines (and everything between)
            in_doc = not in_doc
            continue
        if in_doc or s.startswith(("//", "#", "*", "/*", '"""')):
            continue
        line = re.sub(r"keywords:\s*'[^']*'", "", line)                 # search synonyms
        line = re.sub(r"\s(//|#)\s.*$", "", line) if p.suffix == ".py" or "http" not in line else line
        yield n, line


def test_retired_names_are_gone_from_visible_text() -> None:
    bad = []
    for p in _sources():
        for n, line in _visible_lines(p):
            for pat, use in RETIRED.items():
                m = re.search(pat, line, re.I)
                if m and not _allowed(p, line, m):
                    bad.append(f"{p.relative_to(ROOT)}:{n}: '{m.group(0)}' -> {use}")
    assert not bad, "\n".join(bad[:40])


def _allowed(p: Path, line: str, m: re.Match) -> bool:
    w = m.group(0).lower()
    if w in ("accuspanning",):
        return "opname-bij-lage-accuspanning" in line or '"alfa_accuspanning_' in line or '"accuspanning": ' in line or "log." in line or "batteriespannung" in line   # a script id, the id of a measured value, an alias a user may type, a log line, a CSV header alias (tune/logimport.py)
    return False


def test_demo_note_only_on_thuis() -> None:
    users = [p.name for p in (WEB / "js").glob("**/*.js") if p.name != "ui.js" and "<${DemoNote}" in p.read_text()]
    assert users == ["home.js"], users


def test_never_tested_on_a_real_car_only_where_it_writes_or_on_thuis() -> None:
    allowed = {"home.js", "start.js", "coding.js", "functions.js", "carcard.js", "common.js"}     # Thuis + steps, Coderen, Functies (write dialog), the car card, Tunen (screens/tune/common.js: Overzicht + Schrijven)
    phrase = re.compile(r"nog nooit op een echte|nog niet op een echte auto getest|niet op een echte auto getest|nooit op een echte", re.I)
    found = sorted({p.name for p in (WEB / "js").glob("**/*.js") if phrase.search(p.read_text())})
    assert set(found) <= allowed, found


def test_tab_bar_uses_the_full_names() -> None:
    app = (WEB / "js" / "app.js").read_text()
    assert "short:" not in app and "r.short" not in app


HERE = Path(__file__).resolve().parent
NODE = shutil.which("node")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_names_demo_note_and_claim_on_every_screen_in_both_modes() -> None:
    port = _free_port()
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(WEB)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/index.html", timeout=1).read()
                break
            except Exception:
                time.sleep(0.1)
        r = subprocess.run([NODE, str(HERE / "ui_names.mjs"), f"http://127.0.0.1:{port}"], capture_output=True, text=True, timeout=1200, cwd=str(HERE))
        if r.returncode == 77:
            pytest.skip("playwright-core not available")
        print(r.stdout)
        assert r.returncode == 0, f"{r.stdout}\n{r.stderr}"
    finally:
        srv.terminate()
        srv.wait(timeout=10)


def test_every_icon_that_a_screen_asks_for_exists():
    """An unknown name silently shows the "i" of information, which nobody notices in the code."""
    js = WEB / "js"
    known = set(re.findall(r"^\s+([a-zA-Z0-9]+): ['`\"]", (js / "icons.js").read_text(encoding="utf-8"), re.M))
    use = re.compile(r"""(?:\bicon|<\$\{Icon\} name)=["']([A-Za-z0-9]+)["']|\bicon: ['"]([A-Za-z0-9]+)['"]""")
    asked = {(p.name, a or b) for p in js.rglob("*.js") for a, b in use.findall(p.read_text(encoding="utf-8"))}
    assert len(asked) > 100 and not {x for x in asked if x[1] not in known}
