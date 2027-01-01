import pytest

from autocan.adapters.simulator import SimulatorAdapter


@pytest.fixture(autouse=True)
def _home(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTOCAN_HOME", str(tmp_path / "home"))


@pytest.fixture
async def sim():
    """connect(**options) -> a connected simulator adapter; all closed afterwards."""
    made = []

    async def connect(**options):
        ad = SimulatorAdapter("giulia", {"broadcast": False, **options})
        await ad.connect()
        made.append(ad)
        return ad
    yield connect
    for ad in made:
        await ad.close()


class Job:
    def __init__(self):
        self.notes = []

    def note(self, text):
        self.notes.append(text)

    def update(self, *_a):
        pass


@pytest.fixture
def job():
    return Job()


async def every_id():
    """The gate of a scan that may ask on any id (Session._loose_gate decides that in the program)."""
    return lambda _id: True
