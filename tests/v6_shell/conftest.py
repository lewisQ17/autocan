"""Fixtures of the v6 shell tests (package c): only node-driven logic tests and static CSS scans, no server needed."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parents[2] / "autocan" / "web"


@pytest.fixture(scope="session")
def web() -> Path:
    return WEB


@pytest.fixture(scope="session")
def node() -> str:
    exe = shutil.which("node")
    if exe is None:
        pytest.skip("node niet gevonden")
    return exe
