"""The packaging files hang together: one version, pinned downloads, a smoke test behind every package."""
import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
WF = ROOT / ".github/workflows"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]


def read(rel):
    return (ROOT / rel).read_text("utf-8")


def test_the_version_has_one_source():
    from autocan.session.core import _version
    assert _version() == VERSION
    assert "AppVersion={#AppVersion}" in read("packaging/autocan.iss") and "/DAppVersion=$version" in read("packaging/build_windows.ps1")
    assert 'copy_metadata("autocan")' in read("packaging/autocan.spec"), "the packaged program must know its own version"
    assert 'want="v$(sed' in read(".github/workflows/release.yml")


def test_without_package_data_the_version_still_comes_from_the_source(monkeypatch):
    import importlib.metadata as md

    from autocan.session import core

    def gone(_name):
        raise md.PackageNotFoundError
    monkeypatch.setattr(md, "version", gone)
    assert core._version() == VERSION


def test_every_workflow_action_is_pinned_and_read_only():
    for p in WF.glob("*.yml"):
        text = p.read_text("utf-8")
        for use in re.findall(r"uses: (\S+)", text):
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", use), (p.name, use)
        assert re.search(r"^permissions:", text, re.M), p.name


def test_linux_download_is_pinned_and_every_package_is_smoke_tested():
    sh = read("packaging/build_linux.sh")
    assert len(re.findall(r"SHA=[0-9a-f]{64}", sh)) == 2 and "sha256sum -c" in sh and "RUNTIME_TAG=2" in sh
    wf = read(".github/workflows/packages.yml")
    assert "smoke.sh autocan" in wf and "AppImage" in wf and "= 403" in wf and "ubuntu-22.04-arm" in wf
    assert "linux-arm64" in read(".github/workflows/release.yml")


def test_container_runs_as_a_normal_user_behind_the_pairing_code():
    d = read("deploy/Dockerfile")
    assert re.search(r"^USER autocan$", d, re.M) and '"--lan"' in d and "VOLUME /data" in d and "HEALTHCHECK" in d


def test_ci_runs_on_windows_and_macos():
    ci = read(".github/workflows/ci.yml")
    assert "windows-latest, macos-latest" in ci
    for part in re.search(r"loadfile (tests/adapters .*)", ci).group(1).split():
        assert (ROOT / part).exists(), part


@pytest.mark.skipif(sys.platform == "win32", reason="bash op Windows is een andere")
@pytest.mark.parametrize("script", ["packaging/build_linux.sh", "deploy/smoke.sh", "deploy/raspberrypi.sh"])
def test_shell_scripts_parse(script):
    subprocess.run(["bash", "-n", str(ROOT / script)], check=True, timeout=20)
