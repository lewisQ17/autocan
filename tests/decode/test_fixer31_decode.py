"""v3.1 fixer: the 'Druk iets in' feed is not flooded by continuous values, 'Dit was ik' refuses a frame that carries one, DBC fields that
nobody named do not look "vrij zeker", and the bit-flip heatmap has data."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest

from autocan.core.model import Blocked, CanFrame
from autocan.decode import engine as eng
from autocan.decode.bits import make_run
from autocan.decode.segment import Found
from autocan.session.errors import NotFound
from test_manager import feed, make, press_action, pump


def _slow_odometer_with_button(i, pressed):
    """Byte 0 = a button bit, bytes 1-3 = a 24-bit odometer that counts up every 25 frames (0.5 s), no counter, no checksum."""
    odo = 100000 + i // 25
    return bytes([0x40 if pressed else 0x00]) + odo.to_bytes(3, "big") + bytes(4)


async def test_a_slowly_counting_value_is_not_news_but_the_button_is(tmp_path):
    m = make(tmp_path)
    m._running = True
    t0 = time.time() - 40
    payloads = [_slow_odometer_with_button(i, 1500 <= i < 1530) for i in range(1800)]
    for start in range(0, 1800, 300):
        feed(m, 0x3E8, payloads[start:start + 300], t0 + start * 0.02, 0.02)
        await pump(m)
    items = m.changed(0)["items"]
    assert items, "de knop had moeten opvallen"
    assert not any("kilometer" in (e["desc"] or "").lower() for e in items)
    wide = [e for e in items if isinstance(e["to"], int) and e["to"] > 1000]
    assert wide == [], wide                                           # no 'from 100012 to 100013' lines


async def test_dit_was_ik_refuses_a_frame_with_a_continuous_value(tmp_path):
    m = make(tmp_path)
    await press_action(m, payload_fn=lambda i, p: _slow_odometer_with_button(i, p))
    with pytest.raises(Blocked, match="steeds verandert"):
        await m.action({"bus": 0, "id": 0x2A0, "name": "Kilometerstand", "window_s": 10})
    assert m._learned.list() == []
    await m.close()


def _found(length, flips_at=None, kind="waarde", enum=None):
    run = make_run(8, length, "big", 4)
    st = SimpleNamespace(flips=[0] * 32)
    for p in flips_at or []:
        st.flips[p] = 9
    return Found(run, kind, enum=enum), st


def test_a_very_wide_field_needs_fewer_changes_to_count():
    run = make_run(0, 24, "big", 4)
    st = SimpleNamespace(flips=[0] * 32)
    st.flips[8] = 2                                                   # an odometer that ticked twice
    assert eng._continuous(Found(run, "waarde"), st) is True
    st.flips[8] = 1
    assert eng._continuous(Found(run, "waarde"), st) is False


def test_only_wide_moving_measurements_count_as_continuous():
    f, st = _found(8, flips_at=range(8, 16))
    assert eng._continuous(f, st) is True
    f, st = _found(8)                                                 # an 8-bit setting that never moves (backlight level)
    assert eng._continuous(f, st) is False
    f, st = _found(3, flips_at=range(8, 16))                          # short: a switch position
    assert eng._continuous(f, st) is False
    f, st = _found(8, flips_at=range(8, 16), enum=[0, 1, 2])          # named values
    assert eng._continuous(f, st) is False
    f, st = _found(8, flips_at=range(8, 16), kind="vlag")
    assert eng._continuous(f, st) is False


def test_unnamed_dbc_fields_get_a_low_confidence():
    def sig(name, length=1):
        return SimpleNamespace(name=name, start=0, length=length, byte_order="big_endian", is_multiplexer=False, is_signed=False, scale=1,
                               offset=0, unit="", is_float=False, multiplexer_signal=None, multiplexer_ids=None)
    msg = SimpleNamespace(frame_id=0x100, is_extended_frame=False, length=4, name="EPS_1",
                          signals=[sig("UNKNOWN_1"), sig("NEW_SIGNAL_2", 8), sig("STEERING_ANGLE", 8)])
    found = eng.Engine._known_fields(msg, 4, SimpleNamespace(certain=True, name="fca_giorgio"), set())
    conf = {f.name: f.confidence for f in found}
    assert conf["UNKNOWN_1"] <= 0.4 and conf["NEW_SIGNAL_2"] <= 0.4
    assert conf["STEERING_ANGLE"] >= 0.8                              # a named signal keeps its confidence


async def test_bitflips_count_what_changed(tmp_path):
    m = make(tmp_path)
    m._running = True
    t0 = time.time() - 30
    payloads = [bytes([i % 2, 0, 0, 0]) for i in range(400)]          # bit 0 of byte 0 toggles every frame
    feed(m, 0x2B0, payloads, t0, 0.02)
    await pump(m)
    out = m.bitflips(0, 0x2B0, None)
    assert out["dlc"] == 4 and out["frames"] == 400 and out["max_flips"] >= 300
    hot = [b for b in out["bits"] if b["flips"] > 0]
    assert [(b["byte"], b["bit"]) for b in hot] == [(0, 0)] and hot[0]["rate"] > 0
    assert len(out["bits"]) == 32
    with pytest.raises(NotFound):
        m.bitflips(0, 0x999, None)
