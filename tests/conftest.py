"""For every test: the macOS Bluetooth permission check (autocan/core/discovery.py) asks the real computer. Tests bring their own fake
Bluetooth, so the answer is fixed here; tests/server/test_nazicht.py checks the guard itself."""
import pytest


@pytest.fixture(autouse=True)
def _bluetooth_allowed(monkeypatch):
    from autocan.core import discovery
    monkeypatch.setattr(discovery, "_mac_ble_ok", True)
