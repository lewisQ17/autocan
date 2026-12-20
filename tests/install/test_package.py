"""The package is complete and starts on its own: build a wheel from a copy, install only that wheel in a clean environment, start it from
another folder and check over HTTP (scripts/controleer-pakket.py does the work and prints PAKKET OK). Needs internet and `build` or `uv`."""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("controleer_pakket", ROOT / "scripts" / "controleer-pakket.py")
cp = importlib.util.module_from_spec(spec)
sys.modules["controleer_pakket"] = cp
spec.loader.exec_module(cp)


def test_every_data_file_below_autocan_is_listed_for_the_wheel():
    files = {p.as_posix() for p in cp.project_files()}
    for must in ("autocan/web/index.html", "autocan/web/js/screens/start.js", "autocan/sim/registry.py", "autocan/functions/recipes/vag_golf.json"):
        assert must in files
    assert not any("__pycache__" in f or f.endswith((".pyc", ".DS_Store")) for f in files)
    assert any(f.startswith("autocan/script/library/") for f in files) and any(f.startswith("autocan/vehicles/data/opendbc/") for f in files)


def test_pyproject_ships_every_non_python_file_of_the_package():
    import tomllib
    cfg = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert cfg["tool"]["setuptools"]["package-data"]["autocan"] == ["**/*"]
    assert "autocan*" in cfg["tool"]["setuptools"]["packages"]["find"]["include"]
    assert cfg["project"]["requires-python"] == ">=3.11" and cfg["project"]["scripts"]["autocan"] == "autocan.__main__:main"
    assert {d.split(">")[0] for d in cfg["project"]["dependencies"]} >= {"aiohttp", "pyserial", "bleak", "python-can", "cantools"}


@pytest.mark.skipif(not (shutil.which("uv") or subprocess.run([sys.executable, "-c", "import build"], capture_output=True).returncode == 0),
                    reason="geen bouwgereedschap (build of uv)")
def test_the_wheel_installs_in_a_clean_environment_and_starts_with_its_data(capfd):
    sys.path.insert(0, str(ROOT / "install"))
    import bootstrap as bs
    if not bs.internet_works():
        pytest.skip("geen internet: de onderdelen kunnen niet worden gedownload")
    found = bs.find_pythons()
    chosen = bs.choose_python(found, (3, 11))
    assert chosen, "geen geschikte Python"
    rc = cp.main(["--python", chosen["cmd"][0]])
    out = capfd.readouterr().out
    assert rc == 0 and out.strip().endswith("PAKKET OK"), out[-3000:]
