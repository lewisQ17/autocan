"""For every test: the macOS Bluetooth permission check (autocan/core/discovery.py) asks the real computer. Tests bring their own fake
Bluetooth, so the answer is fixed here; tests/server/test_nazicht.py checks the guard itself."""
import pytest


@pytest.fixture(autouse=True)
def _bluetooth_allowed(monkeypatch):
    from autocan.core import discovery
    monkeypatch.setattr(discovery, "_mac_ble_ok", True)


@pytest.fixture(autouse=True)
def _never_the_real_receiver(monkeypatch):
    """No test may send anything to the real contributions receiver; a test that needs one brings its own address."""
    monkeypatch.setenv("AUTOCAN_CONTRIBUTE_URL", "")
