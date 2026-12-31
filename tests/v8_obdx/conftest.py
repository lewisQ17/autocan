import pytest

from autocan.adapters.simulator import SimulatorAdapter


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
