"""Review fix: the read-back verifies what was WRITTEN, and refuses a method that cannot read it all back."""
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, sim_checksum_fix
from autocan.tune.flash import FlashJob
from autocan.tune.ident import identify
from autocan.tune.plugins import SimMethod
from autocan.sim.tune_ecu import TUNE_ECU_TX_ID
from flash_helpers import SERIAL, Clock, LocalSimChecksum, make_guard, sim_adapter, tune_ecu, uds_for

GOOD = dict(battery_v=13.4, charger_confirmed=True, human=True)


async def _run(tmp_path, read_regions, write_regions=None):
    clock = Clock()
    guard, _bus, _settings = make_guard(tmp_path, clock=clock)
    adapter = await sim_adapter()
    try:
        ecu = tune_ecu(adapter)
        ident = await identify(lambda a: uds_for(adapter), TUNE_ECU_TX_ID)
        plugin = SimMethod()
        job = FlashJob(tmp_path / "home", uds_factory=lambda: uds_for(adapter), ident=ident, plugin=plugin, guard=guard,
                       checksum=LocalSimChecksum(), adapter_kind="simulator", wired=True, clock=clock)
        rec = await job.read_backup(**GOOD)
        img = bytearray(ecu.flash)
        img[0x1000:0x1010] = bytes(range(16))
        new = sim_checksum_fix(bytes(img))
        await job.dry_run(new)
        plugin.read_regions = read_regions
        if write_regions is not None:
            plugin.write_regions = write_regions
        st = await job.run(new, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
        return st, ecu, new
    finally:
        await adapter.close()


async def test_a_method_that_cannot_read_back_all_it_wrote_is_not_reported_as_verified(tmp_path):
    st, _ecu, _new = await _run(tmp_path, read_regions=((0, SIM_FLASH_SIZE // 2),))
    assert st["state"] == "mislukt"
    assert "teruglezen" in (st["result"] or {}).get("message", "") or "teruglezen" in str(st)


async def test_full_read_back_still_verifies(tmp_path):
    st, ecu, new = await _run(tmp_path, read_regions=((0, SIM_FLASH_SIZE),))
    assert st["state"] == "gelukt" and st["result"]["verified"] is True and bytes(ecu.flash) == new
