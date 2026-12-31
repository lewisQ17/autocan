"""Items 4-7: named blocks, the optional method attributes (undone after every outcome), voltage and log during a transfer.
Simulator only."""
import asyncio
import zlib

import pytest

from autocan.core.model import AdapterError, Blocked
from autocan.flashtools import buslog
from autocan.flashtools.buslog import JobLog, JobUds, describe, list_logs, log_path
from autocan.sim.tune_ecu import SIM_BLOCKS, SIM_FLASH_SIZE, sim_checksum_fix
from autocan.tune import flash as fl
from autocan.tune.flash import FlashJob, blocks_of, interrupted_flash, journal_path, without
from autocan.tune.ident import identify
from autocan.tune.plugins import SimMethod
from tests.tune.flash.flash_helpers import (SERIAL, TUNE_ECU_TX_ID, Clock, LocalSimChecksum, make_guard, sim_adapter, tune_ecu,
                                            uds_for)

GOOD = dict(battery_v=13.4, charger_confirmed=True, human=True)


class Env:
    def __init__(self, tmp_path):
        self.home, self.clock = tmp_path / "home", Clock()
        self.guard, *_ = make_guard(tmp_path, clock=self.clock)

    async def start(self):
        self.adapter = await sim_adapter()
        self.ecu = tune_ecu(self.adapter)
        self.stock = bytes(self.ecu.flash)
        self.ident = await identify(lambda a: uds_for(self.adapter), TUNE_ECU_TX_ID)
        return self

    async def ready(self, plugin=None, img=None, blocks=None, **kw):
        job = FlashJob(self.home, uds_factory=lambda: uds_for(self.adapter), ident=self.ident, plugin=plugin or SimMethod(),
                       guard=self.guard, checksum=LocalSimChecksum(), adapter_kind="simulator", wired=True, clock=self.clock, **kw)
        rec = job.backups.save(self.ident, self.stock)
        dry = await job.dry_run(img if img is not None else self.stock, blocks)
        assert dry["ok"], dry
        return job, dict(typed_serial=SERIAL, backup_id=rec["id"], blocks=blocks, **GOOD)


@pytest.fixture
async def env(tmp_path):
    e = await Env(tmp_path).start()
    yield e
    await e.adapter.close()


def change(base: bytes, *at: int) -> bytes:
    img = bytearray(base)
    for a in at:
        img[a:a + 16] = bytes(range(16))
    return sim_checksum_fix(bytes(img))


def on(job, phase, fn, frac=0.0):
    job.subscribe(lambda ev: fn() if ev["phase"] == phase and ev["fraction"] >= frac else None)


# ---- named blocks ----
async def test_only_the_chosen_block_is_erased_and_written(env):
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img, blocks=["kalibratie"])
    st = await job.run(img, **kw)
    assert st["state"] == "gelukt" and st["result"]["blocks"] == ["kalibratie"], st
    assert bytes(env.ecu.flash) == img and env.ecu.downloads == len(SIM_BLOCKS[0]["regions"])
    log = log_path(env.home, st["log"]).read_text()
    assert log.count("> 31 01 FF 00") == 2


async def test_a_block_is_refused_before_erasing_when_the_rest_of_the_computer_differs(env):
    img = change(env.stock, 0x200, 0x2000)                     # also changes the program block, which is not chosen
    job, kw = await env.ready(img=img, blocks=["kalibratie"])
    st = await job.run(img, **kw)
    assert st["state"] == "mislukt" and "Buiten de gekozen blokken" in st["result"]["message"]
    assert bytes(env.ecu.flash) == env.stock and env.ecu.downloads == 0
    assert interrupted_flash(env.home) is None and env.ecu.session == 1


async def test_block_rules(env):
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    assert not (await job.dry_run(img, ["bestaat-niet"]))["ok"]
    with pytest.raises(Blocked):                               # a dry run of the whole image does not count for one block
        await job.run(img, **{**kw, "blocks": ["kalibratie"]})
    assert env.ecu.downloads == 0

    class Outside(SimMethod):
        blocks = ({"id": "x", "name": "X", "regions": ((0, SIM_FLASH_SIZE + 1),)},)

    class Overlap(SimMethod):
        blocks = ({"id": "x", "name": "X", "regions": ((0, 64),)}, {"id": "y", "name": "Y", "regions": ((32, 96),)})
    assert blocks_of(Outside()) == blocks_of(Overlap()) == [] and len(blocks_of(SimMethod())) == 2
    assert without([(0, 100)], [(10, 20), (90, 200)]) == [(0, 10), (20, 90)]

    class Old(SimMethod):                                      # an owner's own write without the new keywords
        async def write(self, uds, data, progress=None):
            await super().write(uds, data, progress)
    job, kw = await env.ready(Old(), img)
    assert "losse blokken" in " ".join((await job.dry_run(img, ["kalibratie"]))["problems"])
    assert (await job.run(img, **kw))["state"] == "gelukt"


# ---- optional attributes ----
async def test_fault_storage_and_messages_are_off_during_the_write_and_on_after(env):
    seen = []
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    on(job, "overdracht", lambda: seen.append((env.ecu.faults_off, env.ecu.messages_off)))
    st = await job.run(img, **kw)
    assert st["state"] == "gelukt" and set(seen) == {(True, True)}
    assert env.ecu.quiet_seen == ["8502", "280301", "280001", "8501"] and st["notes"] == []


@pytest.mark.parametrize("phase", ["beveiliging", "wissen", "overdracht", "controle"])
async def test_both_come_back_after_a_failure_in_every_phase(env, phase):
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    on(job, phase, job.abort)
    st = await job.run(img, **kw)
    assert st["state"] == "afgebroken" and not env.ecu.faults_off and not env.ecu.messages_off
    assert env.ecu.quiet_seen[-2:] == ["280001", "8501"]
    assert env.ecu.session == (1 if phase == "beveiliging" else 2)         # half-written stays in its programming session


async def test_what_the_computer_does_not_confirm_is_said(env):
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    real = env.ecu._sid_85
    env.ecu._sid_85 = lambda p: real(p) if p[1] == 2 else b"\x7f\x85\x22"
    st = await job.run(img, **kw)
    assert st["state"] == "gelukt" and any("foutopslag" in n for n in st["notes"])


class Extra(SimMethod):
    fingerprint_did = 0xF15A
    check_routine_params = b"\x01\x02"

    def fingerprint(self):
        return b"AUTOCAN-TEST"


async def test_fingerprint_and_check_parameters(env):
    img = change(env.stock, 0x200)
    env.ecu.need_fingerprint, env.ecu.check_params = True, b"\x01\x02"
    job, kw = await env.ready(img=img)
    assert (await job.run(img, **kw))["state"] == "mislukt" and bytes(env.ecu.flash) == env.stock
    job, kw = await env.ready(Extra(), img)
    assert (await job.run(img, **kw))["state"] == "gelukt"
    assert env.ecu.fingerprints == {0xF15A: b"AUTOCAN-TEST"} and bytes(env.ecu.flash) == img


async def test_a_fingerprint_never_goes_to_the_vin_or_serial_number(env):
    class Vin(Extra):
        fingerprint_did = 0xF190

    class Serial(Extra):
        fingerprint_did = 0xF18C
    job, _kw = await env.ready()
    for cls in (Vin, Serial):
        job.plugin = cls()
        assert "vingerafdruk" in " ".join((await job.dry_run(env.stock))["problems"])
        with pytest.raises(fl.FlashError):
            await job.plugin.write(uds_for(env.adapter), env.stock)
    assert env.ecu.fingerprints == {} and env.ecu.downloads == 0


class Packed(SimMethod):
    data_format = 0x10

    def encode_block(self, start, end, data):
        return zlib.compress(data)


async def test_the_owners_packing_is_used_for_writing_and_not_for_reading_back(env):
    img = change(env.stock, 0x200)
    job, kw = await env.ready(Packed(), img)
    assert (await job.run(img, **kw))["state"] == "gelukt" and bytes(env.ecu.flash) == img


async def test_a_bug_in_the_owners_packing_shows_in_the_dry_run_and_never_erases(env):
    class Buggy(SimMethod):
        def encode_block(self, start, end, data):
            raise ValueError("GEHEIM")
    job, kw = await env.ready()
    job.plugin = Buggy()
    r = await job.dry_run(env.stock)
    assert not r["ok"] and "ValueError" in str(r) and "GEHEIM" not in str(r)
    st = await job.run(env.stock, **kw)                         # even if the dry run had been fine before
    assert st["state"] == "mislukt" and env.ecu.erased == [] and env.ecu.session == 1


async def test_keep_alive_fills_the_silence_and_stops_with_the_job(env):
    uds = JobUds(uds_for(env.adapter))
    uds.keep_alive(0.05)
    await uds.request(b"\x10\x03")
    await asyncio.sleep(0.4)
    n = env.ecu.tester_present
    assert n >= 2 and env.ecu.session == 3
    await uds.stop()
    await asyncio.sleep(0.2)
    assert env.ecu.tester_present == n


# ---- voltage ----
async def test_a_low_voltage_warns_and_never_stops_the_write(env, monkeypatch):
    monkeypatch.setattr(buslog, "BATTERY_EVERY", 0.0)
    volts = iter([13.1, 11.9] + [12.0] * 500)

    async def adapter_reading():
        return next(volts)
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img, battery=adapter_reading)
    st = await job.run(img, **kw)
    assert st["state"] == "gelukt" and st["battery"]["lowest"] == 11.9 and st["battery"]["low"] is True
    assert "accu 11.9 V" in log_path(env.home, st["log"]).read_text()


@pytest.mark.parametrize("how", ["raises", "none", "slow"])
async def test_a_voltage_reading_that_does_not_work_is_not_asked_again(env, monkeypatch, how):
    monkeypatch.setattr(buslog, "BATTERY_EVERY", 0.0)
    monkeypatch.setattr(buslog, "BATTERY_SLOW", 0.01)
    calls = []

    async def reading():
        calls.append(1)
        if how == "raises":
            raise AdapterError("x")
        if how == "slow":
            await asyncio.sleep(0.05)
            return 13.0
        return None
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img, battery=reading)
    assert (await job.run(img, **kw))["state"] == "gelukt" and len(calls) == 1


async def test_voltage_is_only_read_between_data_blocks(monkeypatch):
    monkeypatch.setattr(buslog, "BATTERY_EVERY", 0.0)
    order = []

    class Fake:
        async def request(self, payload, timeout=1.0):
            order.append(payload[0])
            return bytes([payload[0] + 0x40, 1])

    async def reading():
        order.append("V")
        return 13.0
    uds = JobUds(Fake(), battery=reading)
    for p in (b"\x27\x01", b"\x27\x02\x00", b"\x31\x01", b"\x34\x00", b"\x36\x01\xaa", b"\x37", b"\x11\x01"):
        await uds.request(p)
    assert order == [0x27, 0x27, 0x31, 0x34, 0x36, "V", 0x37, 0x11]


# ---- log ----
async def test_the_log_holds_the_steps_but_no_seed_key_or_flash_content(env):
    pairs = []
    real = SimMethod.security_key

    class Spy(SimMethod):
        def security_key(self, seed, level):
            key = real(self, seed, level)
            pairs.append((seed, key))
            return key
    img = change(env.stock, 0x200)
    job, kw = await env.ready(Spy(), img)
    st = await job.run(img, **kw)
    text = log_path(env.home, st["log"]).read_text()
    assert "> 27 02 [4 bytes verborgen]" in text and "< 67 01 [4 bytes verborgen]" in text and "> 36 01 [256 bytes, crc32" in text
    for secret in pairs[0]:
        assert secret.hex(" ").upper() not in text and secret.hex() not in text.lower()
    assert "gelukt en teruggelezen" in text and list_logs(env.home)[0]["kind"] == "schrijven"


def test_log_masks_and_paths(tmp_path):
    assert "AA" not in describe(b"\x29\x03" + b"\xaa" * 20) and "AA" not in describe(b"\x67\x05\xaa\xaa")
    assert describe(b"\x31\x01\xff\x00") == "31 01 FF 00" and describe(b"\x63" + b"\x11" * 9).startswith("63 [9 bytes")
    lg = JobLog(tmp_path, "backup", {"x": "a\nb"})
    lg.exchange(b"\x27\x01", None, AdapterError("Onverwacht antwoord: 67 01 DE AD"))
    lg.close()
    text = log_path(tmp_path, lg.id).read_text()
    assert "DE AD" not in text and "x: a b" in text
    assert log_path(tmp_path, "../../backups.key") is None
    for _ in range(buslog.KEEP_LOGS + 5):
        JobLog(tmp_path, "backup", {}).close()
    assert len(list_logs(tmp_path)) == buslog.KEEP_LOGS


async def test_a_full_disk_never_stops_a_write(env, monkeypatch):
    """Log and journal fail from the first erase on: the write must still finish."""
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    real, full = fl._write_durable, []

    def durable(path, data):
        if full:
            raise OSError(28, "vol")
        real(path, data)
    monkeypatch.setattr(fl, "_write_durable", durable)

    def fill():
        full.append(1)
    on(job, "wissen", fill)
    st = await job.run(img, **kw)
    assert st["state"] == "gelukt" and bytes(env.ecu.flash) == img

    # before the first erase the same failure does stop it
    full.clear()
    await job.dry_run(env.stock)
    on(job, "beveiliging", fill, 1.0)
    st = await job.run(env.stock, **kw)
    assert st["state"] == "mislukt" and bytes(env.ecu.flash) == img


async def test_the_log_cannot_stop_a_job(tmp_path):
    lg = JobLog(tmp_path / "file-not-dir", "backup", {})
    (tmp_path / "x").write_text("")
    bad = JobLog(tmp_path / "x", "backup", {})                # the folder cannot be made
    for one in (lg, bad):
        one.line("a")
        if one._fh is not None:
            one._fh.close()
        one.line("b")
        one.close()


# ---- the journal ----
async def test_a_failed_second_try_keeps_the_warning_about_a_half_written_computer(env):
    """The first write is cut off; the second stops before it erased anything. The computer is still incomplete."""
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    on(job, "overdracht", job.abort, 0.3)
    assert (await job.run(img, **kw))["state"] == "afgebroken"
    job, kw = await env.ready(img=img)
    on(job, "beveiliging", job.abort)
    st = await job.run(img, **kw)
    j = interrupted_flash(env.home)
    assert j is not None and j["incomplete"] is True and j["trusted"] is True
    assert any("NIET uit" in s for s in st["recovery"]) and any("NIET uit" in s for s in j["recovery"])
    with pytest.raises(Blocked, match="niet afgemaakt"):      # half an image must never become the newest back-up
        await job.read_backup(**GOOD)
    job, kw = await env.ready(img=img)
    assert (await job.run(img, **kw))["state"] == "gelukt" and interrupted_flash(env.home) is None


async def test_another_computer_waits_for_an_unfinished_write(env):
    from dataclasses import replace
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    on(job, "overdracht", job.abort, 0.3)
    await job.run(img, **kw)
    env.ident = replace(env.ident, serial="ANDER1")
    job, kw = await env.ready(img=img)
    assert any("andere computer" in p and SERIAL in p for p in job.preflight(img, **{**kw, "typed_serial": "ANDER1"}))


async def test_the_journal_holds_no_vin_and_an_edited_one_is_not_trusted(env):
    env.ident.dids["F190"] = "ZARTEST0000000001"
    img = change(env.stock, 0x200)
    job, kw = await env.ready(img=img)
    on(job, "overdracht", job.abort, 0.3)
    await job.run(img, **kw)
    p = journal_path(env.home)
    raw = p.read_text()
    assert "ZARTEST" not in raw and interrupted_flash(env.home)["trusted"] is True
    p.write_text(raw.replace(SERIAL, "ANDERS000001"))
    assert interrupted_flash(env.home)["trusted"] is False
