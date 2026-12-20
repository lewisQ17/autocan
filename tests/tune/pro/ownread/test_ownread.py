"""Eigen leesmethode (docs/V5.md v5.2): a declarative, READ-ONLY method + an owner-supplied, human-approved key file.

Simulator only. The key file used here is the simulator's own FAKE key (tests only); AutoCAN ships no key algorithm.
"""
from __future__ import annotations

import logging
import os

import pytest

from autocan.adapters.simulator import SimulatorAdapter
from autocan.core.model import NoData
from autocan.protocols.uds import Uds, UdsNegative
from autocan.sim.tune_ecu import SIM_FLASH_BASE, SIM_FLASH_SIZE, TUNE_ECU_TX_ID
from autocan.tune import plugins as plg
from autocan.tune.flash import FlashError
from autocan.tune.model import EcuIdent
from autocan.tune.pro import ownread as orm

SIM_KEY_SRC = '''
SEEN = []


def security_key(seed, level):
    SEEN.append(bytes(seed))
    mask = b"SIM!"
    return bytes(b ^ mask[i % 4] for i, b in enumerate(seed))
'''


def write_key(home, src=SIM_KEY_SRC, name="simkey.py"):
    d = plg.plugin_dir(home) / "keys"
    d.mkdir(parents=True, exist_ok=True)
    p = d / name
    p.write_text(src)
    os.chmod(p, 0o600)
    return p


def base_cfg(**over):
    cfg = {"name": "Mijn motor", "kind": "motor", "tx_id": TUNE_ECU_TX_ID, "extended": True, "session": 0x02,
           "security_level": 0x01, "key_file": "simkey.py", "memory_base": SIM_FLASH_BASE, "image_size": SIM_FLASH_SIZE,
           "read_service": 0x35, "alfid": 0x44}
    cfg.update(over)
    return cfg


async def sim_adapter() -> SimulatorAdapter:
    a = SimulatorAdapter("giulia", {"tune_ecu": True, "parked": True, "broadcast": False, "seed": 1})
    await a.connect()
    return a


def tune_ecu(ad):
    return next(e for e in ad.car.ecus if e.key == "TUNE")


# ---- config validation ---------------------------------------------------------------------------------------------
def test_valid_config_is_normalised():
    c = orm.validate_config(base_cfg(tx_id="0x18DA5AF1", read_regions=[[0, 0x100], ["0x200", "0x400"]]))
    assert c["tx_id"] == 0x18DA5AF1 and c["read_regions"] == [[0, 0x100], [0x200, 0x400]]
    assert c["read_service"] == 0x35 and c["security_level"] == 1 and c["key_file"] == "simkey.py"


@pytest.mark.parametrize("over, word", [
    ({"session": 0x01}, "sessie"), ({"session": 0x04}, "sessie"), ({"session": 0x80}, "sessie"),
    ({"security_level": 0x02}, "beveiligingsniveau"), ({"security_level": 0x43}, "beveiligingsniveau"),
    ({"image_size": 0}, "grootte"), ({"image_size": 16 * 1024 * 1024 + 1}, "grootte"),
    ({"read_regions": [[0, 0x100], [0x80, 0x200]]}, "overlap"), ({"read_regions": [[0, SIM_FLASH_SIZE + 1]]}, "gebied"),
    ({"read_regions": [[0x100, 0x100]]}, "gebied"), ({"read_service": 0x36}, "leesdienst"),
    ({"alfid": 0x45}, "alfid"), ({"alfid": 0x41, "memory_base": 0x1000000}, "adres"),
    ({"alfid": 0x14, "image_size": 0x10000, "memory_base": 0}, "lengte"),
    ({"read_service": 0x23, "max_chunk": 0}, "blok"), ({"read_service": 0x23, "max_chunk": 5000}, "blok"),
    ({"security_level": 0x01, "key_file": None}, "sleutelbestand"),
    ({"security_level": None, "key_file": "simkey.py"}, "sleutelbestand"),
    ({"key_file": "../evil.py"}, "sleutelbestand"), ({"key_file": "x.txt"}, "sleutelbestand"),
    ({"tx_id": 0x7DF}, "functioneel"), ({"tx_id": 0x18DB33F1}, "functioneel"), ({"tx_id": -1}, "adres"),
    ({"kind": "body"}, "motor"), ({"name": ""}, "naam"), ({"extra": 1}, "onbekend"),
])
def test_invalid_configs_are_refused(over, word):
    with pytest.raises(orm.OwnReadError) as e:
        orm.validate_config(base_cfg(**over))
    assert word in str(e.value).lower()


@pytest.mark.parametrize("name", ["Immobilizer", "IMMO box", "RFH", "RF hub", "BCM", "Body computer", "Keyless go",
                                  "Sleutel module", "Startonderbreker", "Wegfahrsperre"])
def test_immobilizer_and_body_targets_are_refused(name):
    with pytest.raises(orm.OwnReadError) as e:
        orm.validate_config(base_cfg(name=name))
    assert "startonderbreker" in str(e.value).lower() or "sleutel" in str(e.value).lower()


# ---- the method itself -----------------------------------------------------------------------------------------------
async def test_write_and_reset_always_refuse():
    m = orm.OwnReadMethod(orm.validate_config(base_cfg()), key_fn=lambda s, l: b"")

    class Never:
        async def request(self, payload, timeout=1.0):
            raise AssertionError("no bus traffic for a write")
    with pytest.raises(FlashError):
        await m.write(Never(), b"\x00" * SIM_FLASH_SIZE)
    with pytest.raises(FlashError):
        await m.reset(Never())


def test_declares_only_the_configured_ecu():
    m = orm.OwnReadMethod(orm.validate_config(base_cfg()), key_fn=None)
    assert m.declares(EcuIdent(address=TUNE_ECU_TX_ID, extended=True), "elm327") is True
    assert m.declares(EcuIdent(address=0x7E0), "elm327") is False
    assert m.families == ()


def test_security_level_without_key_function_refuses():
    with pytest.raises(orm.OwnReadError):
        orm.OwnReadMethod(orm.validate_config(base_cfg()), key_fn=None).check_ready()


# ---- key files: only via the user plug-in trust path ---------------------------------------------------------------
def test_key_file_is_part_of_the_approved_digests(tmp_path):
    write_key(tmp_path)
    assert "keys/simkey.py" in plg.plugin_digests(tmp_path)


def test_key_file_not_loaded_when_user_plugins_off(tmp_path):
    write_key(tmp_path)
    with pytest.raises(plg.KeyFileError) as e:
        plg.load_key_file(tmp_path, "simkey.py", enabled=False, approved=plg.plugin_digests(tmp_path))
    assert "eigen plug-ins" in str(e.value).lower()


def test_key_file_not_loaded_when_not_approved_or_changed(tmp_path):
    p = write_key(tmp_path)
    with pytest.raises(plg.KeyFileError):
        plg.load_key_file(tmp_path, "simkey.py", enabled=True, approved={})
    approved = plg.plugin_digests(tmp_path)
    p.write_text(SIM_KEY_SRC + "\n# gewijzigd\n")
    os.chmod(p, 0o600)
    with pytest.raises(plg.KeyFileError) as e:
        plg.load_key_file(tmp_path, "simkey.py", enabled=True, approved=approved)
    assert "gewijzigd" in str(e.value)


def test_key_file_group_writable_is_refused(tmp_path):
    p = write_key(tmp_path)
    approved = {"keys/simkey.py": "x"}
    os.chmod(p, 0o660)
    with pytest.raises(plg.KeyFileError):
        plg.load_key_file(tmp_path, "simkey.py", enabled=True, approved=approved)


def test_key_file_without_function_is_refused(tmp_path):
    write_key(tmp_path, "X = 1\n")
    with pytest.raises(plg.KeyFileError) as e:
        plg.load_key_file(tmp_path, "simkey.py", enabled=True, approved=plg.plugin_digests(tmp_path))
    assert "security_key" in str(e.value)


def test_key_file_approved_loads(tmp_path):
    write_key(tmp_path)
    fn = plg.load_key_file(tmp_path, "simkey.py", enabled=True, approved=plg.plugin_digests(tmp_path))
    assert fn(b"\x00\x00\x00\x00", 1) == b"SIM!"


def test_key_files_are_not_method_plugins(tmp_path):
    write_key(tmp_path)
    found, warnings = plg.load_user_plugins(tmp_path, enabled=True, approved=plg.plugin_digests(tmp_path))
    assert found == [] and warnings == []


# ---- reads against the simulator ---------------------------------------------------------------------------------------
async def _read(cfg, home, caplog=None):
    write_key(home)
    fn = plg.load_key_file(home, "simkey.py", enabled=True, approved=plg.plugin_digests(home))
    ad = await sim_adapter()
    try:
        m = orm.OwnReadMethod(orm.validate_config(cfg), key_fn=fn)
        data = await m.read(Uds(ad, TUNE_ECU_TX_ID, extended=True))
        return data, bytes(tune_ecu(ad).flash), fn
    finally:
        await ad.close()


async def test_read_with_request_upload_matches_the_sim_flash(tmp_path):
    data, flash, _ = await _read(base_cfg(), tmp_path)
    assert data == flash


async def test_read_with_read_memory_by_address_matches_the_sim_flash(tmp_path):
    data, flash, _ = await _read(base_cfg(read_service=0x23, max_chunk=200), tmp_path)
    assert data == flash


async def test_read_regions_leave_the_rest_ff(tmp_path):
    data, flash, _ = await _read(base_cfg(read_service=0x23, max_chunk=128, read_regions=[[0x100, 0x300]]), tmp_path)
    assert data[0x100:0x300] == flash[0x100:0x300] and data[:0x100] == b"\xff" * 0x100


async def test_seed_and_key_never_reach_the_log(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    _data, _flash, fn = await _read(base_cfg(), tmp_path)
    seeds = list(fn.__globals__["SEEN"])
    assert seeds
    text = caplog.text.lower()
    for seed in seeds:
        key = fn(seed, 1)
        for b in (seed, key):
            assert b.hex() not in text and b.hex(" ") not in text and repr(b).lower() not in text


async def test_sim_rmba_refuses_while_locked():
    ad = await sim_adapter()
    try:
        uds = Uds(ad, TUNE_ECU_TX_ID, extended=True)
        await uds.request(b"\x10\x02")
        with pytest.raises(UdsNegative) as e:
            await uds.request(b"\x23\x44" + SIM_FLASH_BASE.to_bytes(4, "big") + (16).to_bytes(4, "big"))
        assert e.value.nrc == 0x33
    finally:
        await ad.close()


# ---- gateway probe -------------------------------------------------------------------------------------------------------
class ScriptedUds:
    """Records every payload; answers from a script keyed by the first two bytes."""

    def __init__(self, answers):
        self.answers = answers
        self.sent: list[bytes] = []

    async def request(self, payload, timeout=1.0):
        self.sent.append(bytes(payload))
        a = self.answers.get(bytes(payload[:2]))
        if isinstance(a, Exception):
            raise a
        if a is None:
            return bytes([payload[0] + 0x40, payload[1]])
        return a


def _no_key_sent(uds):
    assert all(not (p[0] == 0x27 and p[1] % 2 == 0) for p in uds.sent), uds.sent
    assert uds.sent[-1] == b"\x10\x01"


async def test_probe_seed_returned_means_the_gateway_lets_it_through():
    uds = ScriptedUds({b"\x27\x01": b"\x67\x01\x12\x34\x56\x78"})
    r = await orm.probe(uds, orm.validate_config(base_cfg()))
    assert r["outcome"] == "doorgelaten" and "gateway laat dit door" in r["text"].lower()
    assert "12345678" not in str(r) and "seed" not in r
    _no_key_sent(uds)


async def test_probe_nrc_33_is_a_refusal_with_meaning():
    uds = ScriptedUds({b"\x27\x01": UdsNegative(0x27, 0x33)})
    r = await orm.probe(uds, orm.validate_config(base_cfg()))
    assert r["outcome"] == "geweigerd" and r["nrc"] == 0x33 and "NRC 33" in r["text"] and r["step"] == "beveiliging"
    _no_key_sent(uds)


async def test_probe_nrc_7f_on_session_is_a_refusal():
    uds = ScriptedUds({b"\x10\x02": UdsNegative(0x10, 0x7F)})
    r = await orm.probe(uds, orm.validate_config(base_cfg()))
    assert r["outcome"] == "geweigerd" and r["nrc"] == 0x7F and r["step"] == "sessie"
    assert not any(p[0] == 0x27 for p in uds.sent)
    _no_key_sent(uds)


async def test_probe_timeout_is_no_answer():
    uds = ScriptedUds({b"\x10\x02": NoData("Geen antwoord")})
    r = await orm.probe(uds, orm.validate_config(base_cfg()))
    assert r["outcome"] == "geen_antwoord" and "geen antwoord" in r["text"].lower()
    _no_key_sent(uds)


async def test_probe_without_security_level_only_opens_the_session():
    uds = ScriptedUds({})
    r = await orm.probe(uds, orm.validate_config(base_cfg(security_level=None, key_file=None)))
    assert r["outcome"] == "doorgelaten" and uds.sent == [b"\x10\x02", b"\x10\x01"]


async def test_probe_against_the_sim_sends_no_key():
    ad = await sim_adapter()
    try:
        sent = []
        real = Uds(ad, TUNE_ECU_TX_ID, extended=True)

        class Rec:
            async def request(self, payload, timeout=1.0):
                sent.append(bytes(payload))
                return await real.request(payload, timeout)
        r = await orm.probe(Rec(), orm.validate_config(base_cfg()))
        assert r["outcome"] == "doorgelaten"
        assert [p[:2] for p in sent] == [b"\x10\x02", b"\x27\x01", b"\x10\x01"]
        assert tune_ecu(ad).unlocked is False
    finally:
        await ad.close()


# ---- what kind of computer answers at the target (fail closed) -------------------------------------------------------------
@pytest.mark.parametrize("ident, ok", [
    (EcuIdent(address=0x7E0, family="sim"), True),
    (EcuIdent(address=0x7E0, family="zf_8hp"), True),
    (EcuIdent(address=0x7E0, dids={"F197": "MOTORREGELING"}), True),
    (EcuIdent(address=0x7E0, dids={"F197": "Engine Control Module"}), True),
    (EcuIdent(address=0x7E0, dids={"F197": "Transmission"}), True),
    (EcuIdent(address=0x7E0), False),
    (EcuIdent(address=0x7E0, dids={"F197": "RADIO"}), False),
    (EcuIdent(address=0x7E0, dids={"F197": "IMMOBILIZER"}), False),
    (EcuIdent(address=0x7E0, dids={"F197": "Engine BCM"}), False),
    (EcuIdent(address=0x7E0, family="sim", dids={"F197": "RF HUB"}), False),
])
def test_kind_problem_fails_closed(ident, ok):
    assert (orm.kind_problem(ident) is None) is ok
