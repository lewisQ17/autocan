"""End-to-end flash of the simulator's fake engine computer, plus every flasher-side T4 refusal, abort and recovery."""
import json

import pytest

from autocan.core.model import Blocked
from autocan.sim.tune_ecu import SIM_FLASH_SIZE, TUNE_ECU_TX_ID, sim_checksum_fix, sim_stock_image
from autocan.tune import flash as fl
from autocan.tune.flash import FlashJob, interrupted_flash, journal_path, recovery_steps
from autocan.tune.ident import identify
from autocan.tune.plugins import SimMethod, for_ident
from flash_helpers import SERIAL, Clock, LocalSimChecksum, make_guard, sim_adapter, tune_ecu, uds_for

GOOD = dict(battery_v=13.4, charger_confirmed=True, human=True)


class Env:
    def __init__(self, tmp_path):
        self.tmp = tmp_path
        self.clock = Clock()
        self.guard, self.bus, self.settings = make_guard(tmp_path, clock=self.clock)

    async def start(self, **opts):
        self.adapter = await sim_adapter(**opts)
        self.ecu = tune_ecu(self.adapter)
        self.ident = await identify(lambda a: uds_for(self.adapter), TUNE_ECU_TX_ID)
        return self

    def job(self, **kw):
        args = dict(uds_factory=lambda: uds_for(self.adapter), ident=self.ident,
                    plugin=for_ident(self.ident, "simulator"), guard=self.guard, checksum=LocalSimChecksum(),
                    adapter_kind="simulator", wired=True, clock=self.clock)
        args.update(kw)
        return FlashJob(self.tmp / "home", **args)

    async def backup(self, job):
        return await job.read_backup(**GOOD)

    async def close(self):
        await self.adapter.close()


@pytest.fixture
async def env(tmp_path):
    e = await Env(tmp_path).start()
    yield e
    await e.close()


def edited(base: bytes) -> bytes:
    img = bytearray(base)
    img[0x1000:0x1010] = bytes(range(16))          # "edit a table"
    return sim_checksum_fix(bytes(img))


async def test_full_flash_end_to_end(env):
    assert env.ident.family == "sim"
    job = env.job()
    events = []
    rec = await job.read_backup(**GOOD, progress=events.append)
    stock = bytes(env.ecu.flash)
    assert rec["sha256"] == fl.sha256(stock) and rec["size"] == SIM_FLASH_SIZE
    assert job.backups.load(rec["id"]) == stock
    assert {"sessie", "beveiliging", "lezen"} <= {e["phase"] for e in events}

    new = edited(stock)
    assert new != stock
    dry = await job.dry_run(new)
    assert dry["ok"] and dry["sha256"] == fl.sha256(new) and dry["blocks_estimate"] == SIM_FLASH_SIZE // 256
    assert job.preflight(new, typed_serial=SERIAL, backup_id=rec["id"], **GOOD) == []

    downloads, resets = env.ecu.downloads, env.ecu.resets
    st = await job.run(new, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "gelukt", st
    assert st["result"] == {"ok": True, "image_sha256": fl.sha256(new), "reset_ok": True, "verified": True}
    assert bytes(env.ecu.flash) == new
    assert env.ecu.downloads == downloads + 1 and env.ecu.resets == resets + 1
    assert env.ecu.session == 1 and env.ecu.app_valid
    seen = [e["phase"] for e in st["events"]]
    for phase in fl.PHASES:
        assert phase in seen, phase
    assert [p for p in dict.fromkeys(seen)] == list(fl.PHASES)
    assert not journal_path(env.tmp / "home").exists()
    assert interrupted_flash(env.tmp / "home") is None
    assert "simulator" in st["honesty"]

    # flash the backup back: the ECU is stock again
    await job.dry_run(stock)
    st2 = await job.run(stock, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st2["state"] == "gelukt" and bytes(env.ecu.flash) == stock


async def test_cal_checksum_plugin_found_automatically(env):
    ck = pytest.importorskip("autocan.tune.checksum")
    if ck.for_family("sim") is None:
        pytest.skip("CAL registreert 'sim' nog niet")
    job = env.job(checksum=None)
    assert job.checksum is not None and job.checksum.verify(bytes(env.ecu.flash))


# ---- refusals: every flasher-side T4 condition ------------------------------------------------------
async def _ready(env, **job_kw):
    job = env.job(**job_kw)
    # reading over the bus is covered by test_full_flash_end_to_end; here the same store gets the ECU's content directly
    rec = job.backups.save(env.ident, bytes(env.ecu.flash))
    img = edited(bytes(env.ecu.flash))
    await job.dry_run(img)
    return job, rec, img


async def _refused(job, img, needle, **over):
    kw = dict(typed_serial=SERIAL, backup_id=None, **GOOD)
    kw.update(over)
    probs = job.preflight(img, **kw)
    assert any(needle in p for p in probs), probs
    before = None
    with pytest.raises(Blocked) as ei:
        await job.run(img, **kw)
    assert any(needle in p for p in ei.value.problems)
    return before


async def test_refuse_not_human(env):
    job, rec, img = await _ready(env)
    stock = bytes(env.ecu.flash)
    for human in (False, None, "ja", 1):
        await _refused(job, img, "alleen een mens", backup_id=rec["id"], human=human)
    assert bytes(env.ecu.flash) == stock and env.ecu.downloads == 0


async def test_refuse_wrong_typed_serial(env):
    job, rec, img = await _ready(env)
    for typed in (None, "", "SIMTUNE0004", SERIAL.lower(), 42):
        await _refused(job, img, "serienummer", backup_id=rec["id"], typed_serial=typed)
    # surrounding spaces are fine
    assert job.preflight(img, typed_serial=f"  {SERIAL} ", backup_id=rec["id"], **GOOD) == []


async def test_refuse_without_dry_run_or_other_image(env):
    job, rec, img = await _ready(env)
    other = edited(img[:5] + b"\x00" + img[6:])
    await _refused(job, other, "proefrun", backup_id=rec["id"])
    env.clock.t += fl.DRY_RUN_MAX_AGE + 1
    env.guard, *_ = make_guard(env.tmp, clock=env.clock)
    job.guard = env.guard
    await _refused(job, img, "proefrun", backup_id=rec["id"])


async def test_refuse_no_backup_missing_or_tampered(env):
    job, rec, img = await _ready(env)
    await _refused(job, img, "back-up", backup_id=None)
    await _refused(job, img, "bestaat niet", backup_id="../../etc/passwd")
    await _refused(job, img, "bestaat niet", backup_id="123_nope")
    d = job.backups.dir
    # bin changed -> sha mismatch
    raw = (d / f"{rec['id']}.bin").read_bytes()
    (d / f"{rec['id']}.bin").write_bytes(b"\x00" + raw[1:])
    await _refused(job, img, "beschadigd", backup_id=rec["id"])
    # bin + sha recomputed by hand -> HMAC mismatch
    meta = json.loads((d / f"{rec['id']}.json").read_text())
    meta["sha256"] = fl.sha256(b"\x00" + raw[1:])
    (d / f"{rec['id']}.json").write_text(json.dumps(meta))
    await _refused(job, img, "HMAC", backup_id=rec["id"])
    (d / f"{rec['id']}.bin").unlink()
    await _refused(job, img, "ontbreekt", backup_id=rec["id"])


async def test_refuse_backup_of_other_ecu(env, tmp_path):
    job, rec, img = await _ready(env)
    from dataclasses import replace
    other = replace(env.ident, serial="ANDER123")
    rec2 = job.backups.save(other, bytes(env.ecu.flash))
    await _refused(job, img, "andere computer", backup_id=rec2["id"])
    newer = replace(env.ident, software="SIMTUNE-SW-02")
    rec3 = job.backups.save(newer, bytes(env.ecu.flash))
    await _refused(job, img, "past niet meer", backup_id=rec3["id"])
    rec4 = job.backups.save(env.ident, bytes(env.ecu.flash)[:100])
    await _refused(job, img, "grootte", backup_id=rec4["id"])


async def test_refuse_without_method_plugin(env):
    job, rec, img = await _ready(env)
    job.plugin = None
    await _refused(job, img, "geen methode-plug-in", backup_id=rec["id"])
    job.plugin = SimMethod()
    job.adapter_kind = "elm327"                       # the sim plug-in declares only the simulator adapter
    await _refused(job, img, "niet voor deze computer", backup_id=rec["id"])


async def test_refuse_without_or_with_failing_checksum(env, monkeypatch):
    job, rec, img = await _ready(env)
    job.checksum = None
    await _refused(job, img, "geen checksum-plug-in", backup_id=rec["id"])
    job.checksum = LocalSimChecksum()
    bad = bytearray(img)
    bad[0x2000] ^= 0xFF
    bad = bytes(bad)
    dry = await job.dry_run(bad)
    assert not dry["ok"] and any("checksum" in p for p in dry["problems"])
    await _refused(job, bad, "keurt het beeld af", backup_id=rec["id"])

    class Boom:
        def verify(self, d):
            raise RuntimeError("x")
    job.checksum = Boom()
    await _refused(job, img, "keurt het beeld af", backup_id=rec["id"])
    monkeypatch.setattr(FlashJob, "_lookup_checksum", staticmethod(lambda fam: None))
    assert env.job(checksum=None).checksum is None


async def test_refuse_wrong_image_size(env):
    job, rec, img = await _ready(env)
    await _refused(job, img + b"\x00", "verwacht", backup_id=rec["id"])
    await _refused(job, b"", "geen beeld", backup_id=rec["id"])


@pytest.mark.parametrize("change,needle", [
    ("allow_write", "Schrijven staat uit"), ("wired", "kabel"), ("speed", "stilstand"), ("rpm", "motor uit"),
    ("battery", "12,6"), ("battery_unknown", "niet gekend"), ("charger", "lader"), ("estop", "noodstop"),
])
async def test_refuse_guard_conditions_via_flasher(env, change, needle):
    job, rec, img = await _ready(env)
    kw = {}
    if change == "allow_write":
        env.settings["allow_write"] = False
    elif change == "wired":
        job.wired = False
    elif change == "speed":
        env.bus.publish("speed", 12.0, "km/h", "obd", t=env.clock())
    elif change == "rpm":
        env.bus.publish("rpm", 900.0, "rpm", "obd", t=env.clock())
    elif change == "battery":
        kw["battery_v"] = 12.4
    elif change == "battery_unknown":
        kw["battery_v"] = None
    elif change == "charger":
        kw["charger_confirmed"] = False
    elif change == "estop":
        env.guard.trip_estop("test")
    await _refused(job, img, needle, backup_id=rec["id"], **kw)
    assert env.ecu.downloads == 0
    assert not journal_path(env.tmp / "home").exists()


async def test_wired_must_be_true_exactly(env):
    job = env.job(wired="ja")
    assert job.wired is False


async def test_read_backup_refusals(env):
    job = env.job()
    with pytest.raises(Blocked):
        await job.read_backup(battery_v=13.4, charger_confirmed=True, human=False)
    with pytest.raises(Blocked):
        await job.read_backup(battery_v=11.0, charger_confirmed=True, human=True)
    job.adapter_kind = "pythoncan"
    with pytest.raises(Blocked):
        await job.read_backup(**GOOD)
    assert env.job(plugin=None).checksum is not None
    with pytest.raises(Blocked):
        await env.job(plugin=None).read_backup(**GOOD)


async def test_guard_is_called_again_right_before_writing(env):
    job, rec, img = await _ready(env)
    calls = []
    real = env.guard.check_tune_write

    def spy(*a, **kw):
        calls.append(a)
        assert kw == {"engine_cut_off": False}
        return real(*a, **kw)
    env.guard.check_tune_write = spy
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "gelukt" and len(calls) == 1
    assert calls[0][0]["tx_id"] == TUNE_ECU_TX_ID and calls[0][2:] == (True, True, True)


# ---- abort, interruption, read-back failure ---------------------------------------------------------
async def test_abort_during_transfer_then_restore_backup(env):
    job, rec, img = await _ready(env)
    stock = bytes(env.ecu.flash)

    def on_event(ev):
        if ev["phase"] == "overdracht" and ev["fraction"] > 0.3:
            job.abort()
    job.subscribe(on_event)
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "afgebroken" and st["result"]["phase"] == "overdracht"
    assert bytes(env.ecu.flash) != stock and bytes(env.ecu.flash) != img       # half written
    assert any("NIET uit" in r for r in st["recovery"]) and any(rec["id"] in r for r in st["recovery"])
    j = interrupted_flash(env.tmp / "home")
    assert j["phase"] == "overdracht" and j["backup_id"] == rec["id"] and j["serial"] == SERIAL
    assert j["image_sha256"] == fl.sha256(img) and j["recovery"]

    # recovery: write the backup back with a fresh job (the ECU still accepts the programming session)
    job2 = env.job()
    await job2.dry_run(stock)
    st2 = await job2.run(stock, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st2["state"] == "gelukt" and bytes(env.ecu.flash) == stock
    assert interrupted_flash(env.tmp / "home") is None


async def test_abort_before_erase_leaves_ecu_untouched(env):
    job, rec, img = await _ready(env)
    stock = bytes(env.ecu.flash)

    def on_event(ev):
        if ev["phase"] == "beveiliging":
            job.abort()
    job.subscribe(on_event)
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "afgebroken" and st["result"]["phase"] in ("sessie", "beveiliging")
    assert bytes(env.ecu.flash) == stock
    assert any("onveranderd" in r for r in st["recovery"])
    assert not journal_path(env.tmp / "home").exists()


async def test_ecu_stops_answering_mid_transfer(env):
    job, rec, img = await _ready(env)
    env.ecu.stall_after_blocks = env.ecu._blocks + 5
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "mislukt" and st["result"]["phase"] == "overdracht"
    assert interrupted_flash(env.tmp / "home")["phase"] == "overdracht"
    assert "failed" in json.loads(journal_path(env.tmp / "home").read_text())


async def test_readback_mismatch_fails(env, monkeypatch):
    job, rec, img = await _ready(env)
    real_read = job.plugin.read

    async def bad_read(uds, progress=None, *, enter=True, leave=True):
        data = bytearray(await real_read(uds, progress, enter=enter, leave=leave))
        data[0] ^= 1
        return bytes(data)
    monkeypatch.setattr(job.plugin, "read", bad_read)
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "mislukt" and "Terugleescontrole mislukt" in st["result"]["message"]
    assert st["result"]["phase"] == "controle"
    assert interrupted_flash(env.tmp / "home")["phase"] == "controle"


async def test_ecu_check_routine_rejects(env, monkeypatch):
    job, rec, img = await _ready(env)
    import autocan.sim.tune_ecu as t
    monkeypatch.setattr(t, "sim_checksum_ok", lambda data: False)
    st = await job.run(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD)
    assert st["state"] == "mislukt" and "eigen controle" in st["result"]["message"]


async def test_running_job_refuses_second_run(env):
    job, rec, img = await _ready(env)
    job.state = "bezig"
    assert any("al een schrijfactie" in p for p in
               job.preflight(img, typed_serial=SERIAL, backup_id=rec["id"], **GOOD))


def test_recovery_texts():
    assert any("onveranderd" in s for s in recovery_steps("sessie", None))
    assert any("herstart" in s for s in recovery_steps("reset", "b1"))
    mid = recovery_steps("wissen", "b1")
    assert any("b1" in s for s in mid) and any("NIET" in s for s in mid)
    for ph in fl.PHASES:
        assert recovery_steps(ph, None)[-1] == fl.HONESTY_NL


def test_interrupted_flash_unreadable(tmp_path):
    p = journal_path(tmp_path)
    p.parent.mkdir(parents=True)
    p.write_text("{kapot")
    j = interrupted_flash(tmp_path)
    assert j["unreadable"] and j["recovery"]
    fl.dismiss_interrupted_flash(tmp_path)
    assert interrupted_flash(tmp_path) is None
    fl.dismiss_interrupted_flash(tmp_path)          # idempotent


def test_backups_list_and_key(tmp_path):
    from autocan.tune.model import EcuIdent
    b = fl.FlashBackups(tmp_path)
    ident = EcuIdent(0x18DA5AF1, True, serial="S1", hardware="H", software="W", family="sim")
    rec = b.save(ident, b"\x01" * 32)
    assert [r["id"] for r in b.list()] == [rec["id"]] and "mac" not in b.list()[0]
    assert b.problem(rec["id"], ident, 32) is None
    key = tmp_path / "tune" / "backups.key"
    assert key.stat().st_mode & 0o777 == 0o600
    key.write_bytes(b"short")
    with pytest.raises(fl.FlashError):
        b.save(ident, b"\x00")
    key.write_bytes(b"\x99" * 32)                   # another key: old backups no longer verify
    assert "HMAC" in b.problem(rec["id"], ident, 32)


def test_uds_method_without_layout_refuses():
    m = fl.UdsMethod()
    with pytest.raises(fl.FlashError):
        m._regions("write")
