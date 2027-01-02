"""Every part can be loaded first, on its own: a plug-in or a script may start anywhere."""
import subprocess
import sys

import pytest


@pytest.mark.parametrize("name", ["vehicles.commands", "vehicles.condition", "vehicles.custom_pids", "vehicles.packs", "vehicles.profile", "vehicles.probe",
                                  "vehicles.traction", "v9.health.read", "session.errors", "session"])
def test_part_loads_on_its_own(name):
    r = subprocess.run([sys.executable, "-c", f"import autocan.{name}"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr[-400:]
