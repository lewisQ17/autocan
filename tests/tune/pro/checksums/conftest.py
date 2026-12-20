"""Keep tune/checksum.py's global registry as it was: other test folders (tests/tune/cal) assert that e.g. "simos18" has no
plug-in when nothing registered one."""
import pytest

from autocan.tune import checksum as ck
from autocan.tune.pro import checksums


@pytest.fixture(autouse=True)
def _restore_registry():
    before = {p.name for p in checksums.PLUGINS if ck.get(p.name) is p}
    yield
    for p in checksums.PLUGINS:
        if p.name not in before and ck.get(p.name) is p:
            ck.unregister(p.name)
