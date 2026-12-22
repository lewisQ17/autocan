"""Schrijfrecht-proef (2026-12-19): write the block's own current bytes back, so nothing changes, and report whether the module
lets AutoCAN write without SecurityAccess. Answers the ADAS-2 question "kan AutoCAN de proxi zelf schrijven?" before any real change."""
import pytest

from autocan.core.model import Blocked
from test_learn_coding import BCM, DID, Env, block  # noqa: F401  (same fakes as the coding tests)


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)


async def test_probe_allowed_writes_the_same_bytes_and_changes_nothing(env):
    r = await env.mgr.probe_write("740", DID, True)
    assert r["verdict"] == "mag" and r["ok"] is True
    assert env.writes() == [bytes([0x2E, DID >> 8, DID & 0xFF]) + block()]
    assert env.ad.dids[DID] == block()
    assert r["backup"]
    assert env.ad.requests[-1] == b"\x10\x01"
    assert "zonder beveiligde toegang" in r["explain"]


async def test_probe_security_needed(tmp_path):
    env = Env(tmp_path, write_error=0x33)
    r = await env.mgr.probe_write("740", DID, True)
    assert r["verdict"] == "beveiliging" and r["ok"] is False and r["nrc"] == 0x33
    assert env.ad.dids[DID] == block()
    assert "beveiligde toegang" in r["explain"]


async def test_probe_no_answer(tmp_path):
    env = Env(tmp_path, write_error="silent")
    r = await env.mgr.probe_write("740", DID, True)
    assert r["verdict"] == "geen_antwoord" and r["ok"] is False


@pytest.mark.parametrize("bad", [None, False, "true", 1])
async def test_probe_needs_literal_confirm(env, bad):
    with pytest.raises(Blocked):
        await env.mgr.probe_write("740", DID, bad)
    assert env.writes() == []


async def test_probe_refuses_engine_module(env):
    with pytest.raises(Blocked):
        await env.mgr.probe_write("7e0", DID, True)
    assert env.writes() == []


async def test_probe_refuses_identification_did(env):
    with pytest.raises(Blocked):
        await env.mgr.probe_write("740", 0xF190, True)
    assert env.writes() == []


async def test_after_coding_points_to_alignment_recipes_that_exist(env):
    """After a proxi change AutoCAN names its own alignment and the v6 recipes for steering, brake sensor, camera and radar calibrations."""
    import json
    from pathlib import Path
    from test_learn_coding import CHANGE
    p = await env.mgr.plan("740", DID, CHANGE)
    assert p["after_recipes"] == ["giorgio_eps_stuurhoek_kalibreren", "giorgio_abs_versnellingssensoren_kalibreren",
                                   "giorgio_abs_druksensor_kalibreren", "giorgio_camera_kalibratie_statisch", "giorgio_radar_uitlijnen"]
    r = await env.mgr.apply(p["plan_id"], True)
    assert r["after_recipes"] == p["after_recipes"]
    assert any("Andere modules afstemmen" in s for s in r["after_steps"])
    src = Path(__file__).resolve().parents[2] / "autocan" / "service" / "recipes" / "fca_giorgio_service.json"
    ids = {it["id"] for it in json.loads(src.read_text(encoding="utf-8"))["items"]}
    assert set(p["after_recipes"]) <= ids
