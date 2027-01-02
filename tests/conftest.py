"""For every test: the macOS Bluetooth permission check (autocan/core/discovery.py) asks the real computer. Tests bring their own fake
Bluetooth, so the answer is fixed here; tests/server/test_nazicht.py checks the guard itself."""
import gc

import pytest


@pytest.fixture(autouse=True)
def _bluetooth_allowed(monkeypatch):
    from autocan.core import discovery
    monkeypatch.setattr(discovery, "_mac_ble_ok", True)


@pytest.fixture(autouse=True, scope="module")
def _short_pauses():
    """Python's own clean-up walks over everything that is alive. After thousands of tests that took up to two seconds, in which a simulated car
    gave up waiting. What outlives a file is left out of the next walks."""
    yield
    gc.collect()
    gc.freeze()
