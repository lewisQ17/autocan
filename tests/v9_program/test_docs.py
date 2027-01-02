"""The documents match the program: every command, option and example they name exists."""
import re
import time
from pathlib import Path

import pytest

from autocan.scripttools import cli

from .test_plugins_updates import add, sha

ROOT = Path(__file__).resolve().parents[2]


def test_every_command_and_option_is_documented():
    text = (ROOT / "docs/CLI.md").read_text("utf-8")
    sub = next(a for a in cli.build_parser()._actions if getattr(a, "choices", None) and "status" in a.choices)
    for name, p in sub.choices.items():
        row = re.search(rf"^\| `autocan {name}\b.*", text, re.M)
        assert row, name
        for a in p._actions:
            for o in a.option_strings:
                assert not o.startswith("--") or o in ("--help", "--port", "--uit") or o in row[0], f"{name} {o}"
    assert set(re.findall(r"^\| `autocan (\w+)", text, re.M)) == set(cli.COMMANDS)


@pytest.mark.parametrize("doc", ["README.md", "README.nl.md", "CONTRIBUTING.md", "ROADMAP.md", "GOVERNANCE.md", "CHANGELOG.md", "docs/API.md", "docs/API-ROUTES.md", "docs/CLI.md",
                                 "docs/PLUGINS.md", "docs/STABILITY.md", "docs/examples/README.md", "docs/START.md", "docs/en/START.md", "docs/HARDWARE.md"])
def test_links_lead_somewhere(doc):
    p = ROOT / doc
    for target in re.findall(r"\]\((?!https?:|#|mailto:)([^)#\s]+)", p.read_text("utf-8")):
        assert (p.parent / target).exists(), target


def test_the_changelog_knows_the_released_version():
    import tomllib
    v = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]
    assert f"## [{v}]" in (ROOT / "CHANGELOG.md").read_text("utf-8"), "add the release to CHANGELOG.md"


async def test_the_example_plugin_works(app):
    from autocan.core.model import CanFrame
    text = (ROOT / "docs/examples/plugin_tacho.py").read_text("utf-8")
    await add(app, text, name="plugin_tacho.py")
    got = await app("POST", "plugins/approve", {"file": "plugin_tacho.py", "sha256": sha(text)})
    assert got["items"][0]["on"] and "tachograph" in got["items"][0]["doc"]
    for data in (b"\0" * 6 + (80 * 256).to_bytes(2, "little"), b"\xff" * 8):
        for fn in list(app.s.agg.observers):
            fn(CanFrame(arb_id=0x0CFE6CEE, data=data, ts=time.time(), extended=True))
    import asyncio
    for _ in range(100):
        if s := app.s.bus.get("plug.plugin_tacho.snelheid"):
            break
        await asyncio.sleep(0.02)
    assert (s.value, s.unit) == (80.0, "km/h")
