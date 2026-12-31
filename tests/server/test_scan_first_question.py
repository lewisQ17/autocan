"""One lost answer to the very first question of a scan does not end the scan; a car that really stays silent still gives the plain message.
Simulated car only."""
from __future__ import annotations

import pytest

from autocan.adapters.simulator import SimulatorAdapter
from autocan.core.model import AdapterTimeout, NoData
from autocan.session import scan
from autocan.session.jobs import JobRunner


async def _scan_losing(first: list[Exception], monkeypatch):
    monkeypatch.setattr(scan, "FIRST_RETRY_WAIT", 0.0)
    ad = SimulatorAdapter("golf", {"car": "golf"})
    await ad.connect()
    real, lost, out = ad.request, list(first), {}

    async def request(*a, **k):
        if lost:
            raise lost.pop(0)
        return await real(*a, **k)

    async def run(job) -> None:
        out["vehicle"], _ = await scan.full_scan(ad, job, False, None)

    ad.request = request
    try:
        job = JobRunner(lambda _j: None).start("scan", run)
        await job.task
    finally:
        await ad.close()
    return job, out.get("vehicle")


@pytest.mark.parametrize("lost", [[], [NoData("weg")], [AdapterTimeout("te laat")]], ids=["none", "no-data", "timeout"])
async def test_scan_survives_one_lost_first_answer(lost, monkeypatch):
    job, vehicle = await _scan_losing(lost, monkeypatch)
    assert job.state == "done", job.error
    assert vehicle["vin"] and vehicle["values"]


async def test_a_silent_car_still_says_check_the_ignition(monkeypatch):
    job, vehicle = await _scan_losing([NoData("weg")] * 20, monkeypatch)      # silent for every kind of question
    assert job.state == "error" and "contact" in job.error and vehicle is None
