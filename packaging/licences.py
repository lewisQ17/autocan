"""The licence texts of everything the packages contain: python packaging/licences.py <folder>. Run by autocan.spec, on the machine that builds."""
from __future__ import annotations

import re
import sys
import sysconfig
import tomllib
from importlib import metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEXT = re.compile(r"(licen[sc]e|copying|notice|authors)", re.I)
START = ("pywebview", "pyinstaller", "pyinstaller-hooks-contrib")


def packages() -> dict[str, metadata.Distribution]:
    """What AutoCAN needs, and what that needs, as far as it is installed here."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["dependencies"]
    todo, out = [*START, *(re.split(r"[\s;<>=!~\[(]", r, maxsplit=1)[0] for r in project)], {}
    while todo:
        name = re.sub(r"[-_.]+", "-", todo.pop()).lower()
        if name in out:
            continue
        try:
            out[name] = d = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            continue
        todo += [re.split(r"[\s;<>=!~\[(]", r, maxsplit=1)[0] for r in d.requires or [] if "extra ==" not in r]
    return out


def crates() -> dict[str, list[Path]]:
    lock = (ROOT / "native" / "Cargo.lock").read_text("utf-8")
    found = {}
    for name, version in re.findall(r'name = "([^"]+)"\nversion = "([^"]+)"\nsource', lock):
        for d in (Path.home() / ".cargo/registry/src").glob(f"*/{name}-{version}"):
            found[f"{name}-{version}"] = [p for p in sorted(d.iterdir()) if p.is_file() and TEXT.search(p.name)]
    return found


def write(out: Path) -> list[str]:
    """One file per part; returns the parts that carry no text of their own (their licence name is in the list)."""
    out.mkdir(parents=True, exist_ok=True)
    lines, bare = ["What is in this program besides AutoCAN itself (GPL-3.0-or-later). Sources and choices: THIRD_PARTY.md.", ""], []
    std = Path(sysconfig.get_path("stdlib"))
    python = next((p for p in (Path(sys.base_prefix) / "LICENSE.txt", std / "LICENSE.txt", Path("/usr/share/doc") / f"python3.{sys.version_info.minor}" / "copyright") if p.is_file()), None)
    parts: dict[str, tuple[str, list[str]]] = {f"Python-{sys.version.split()[0]}": ("PSF-2.0", [python.read_text("utf-8", "replace")] if python else [])}
    home: dict[str, str] = {}
    for name, d in sorted(packages().items()):
        texts = [Path(str(d.locate_file(f))) for f in d.files or [] if TEXT.search(Path(str(f)).name) and ".dist-info" in str(f)]
        m = d.metadata
        licence = m.get("License-Expression") or next((c.rsplit("::", 1)[-1].strip() for c in m.get_all("Classifier") or [] if c.startswith("License ::")), None) or (m.get("License") or "?").split("\n")[0]
        home[f"{name}-{d.version}"] = m.get("Home-page") or next((u.split(",", 1)[1].strip() for u in m.get_all("Project-URL") or []), "")
        parts[f"{name}-{d.version}"] = (licence, [p.read_text("utf-8", "replace") for p in texts if p.is_file()])
    for name, files in sorted(crates().items()):
        parts[f"rust-{name}"] = ("see the text", [p.read_text("utf-8", "replace") for p in files])
    for name, (licence, texts) in parts.items():
        lines.append(f"{name}: {licence}" + ("" if texts else f" (no text in the package itself: {home.get(name) or 'see its source'})"))
        if texts:
            (out / f"{name}.txt").write_text("\n\n".join(texts), "utf-8")
        else:
            bare.append(name)
    (out / "LIST.txt").write_text("\n".join(lines) + "\n", "utf-8")
    return bare


if __name__ == "__main__":
    print("zonder eigen tekst:", ", ".join(write(Path(sys.argv[1]))) or "geen")
