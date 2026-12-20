"""Boundaries, counters, checksums, flags, byte order and signedness on small made-up traffic with a known layout."""
from __future__ import annotations

import math
import random

from autocan.decode.bits import make_run, run_from_chain, swapped
from autocan.decode.segment import analyse, find_checksum
from autocan.session.learn import crc8_j1850
from collections import Counter


def stats(payloads: list[bytes]):
    dlc = len(payloads[0])
    flips = [0] * (dlc * 8)
    vals = [int.from_bytes(p, "big") for p in payloads]
    for a, b in zip(vals, vals[1:]):
        x = a ^ b
        while x:
            low = x & -x
            flips[low.bit_length() - 1] += 1
            x ^= low
    return dlc, flips, len(vals), vals


def run(payloads: list[bytes], long_every: int = 1):
    dlc, flips, n, vals = stats(payloads)
    return analyse(dlc, flips, n, vals[-512:], vals[::long_every][-1200:])


def by_kind(found, kind):
    return [f for f in found if f.kind == kind]


def test_big_endian_value_counter_and_crc():
    frames = []
    for i in range(3000):
        v = int(3000 + 2500 * math.sin(i / 60))
        body = bytes([v >> 8 & 0xFF, v & 0xFF, 0x12, 0, 0, 0, i % 16])
        frames.append(body + bytes([crc8_j1850(body) ^ 0x0A]))
    found = run(frames)
    assert [(f.run.start, f.run.length, f.run.order) for f in by_kind(found, "checksum")] == [(63, 8, "big")]
    assert by_kind(found, "checksum")[0].confidence >= 0.9
    assert [(f.run.start, f.run.length) for f in by_kind(found, "teller")] == [(51, 4)]
    vals = by_kind(found, "waarde")
    assert len(vals) == 1 and vals[0].run.order == "big" and vals[0].run.mask.bit_count() >= 12
    assert by_kind(found, "constant")


def test_little_endian_value_is_kept_whole():
    frames = []
    for i in range(3000):
        v = int(30000 + 25000 * math.sin(i / 40))
        frames.append(v.to_bytes(2, "little") + bytes(6))
    vals = by_kind(run(frames), "waarde")
    assert len(vals) == 1
    assert (vals[0].run.start, vals[0].run.length, vals[0].run.order) == (0, 16, "little")


def test_two_neighbouring_values_are_cut_apart():
    frames = []
    for i in range(4000):
        a = int(2000 + 1500 * math.sin(i / 50))
        b = int(2000 + 1500 * math.sin(i / 17 + 1))
        frames.append(((a << 12) | b).to_bytes(3, "big") + bytes(5))
    vals = by_kind(run(frames), "waarde")
    assert sorted(v.run.start for v in vals) == [7, 11]
    assert all(v.run.length == 12 for v in vals)


def test_signed_value_crossing_zero():
    frames = []
    for i in range(3000):
        v = int(800 * math.sin(i / 70)) & 0xFFFF
        frames.append(v.to_bytes(2, "big") + bytes(6))
    vals = by_kind(run(frames), "waarde")
    assert len(vals) == 1 and vals[0].signed is True


def test_unsigned_value_crossing_the_middle_stays_unsigned():
    frames = []
    for i in range(3000):
        v = int(32768 + 20000 * math.sin(i / 70))
        frames.append(v.to_bytes(2, "big") + bytes(6))
    vals = by_kind(run(frames), "waarde")
    assert len(vals) == 1 and vals[0].signed is False


def test_flags_and_enum():
    rng = random.Random(3)
    frames, door, mode = [], 0, 0
    for i in range(2000):
        if i % 311 == 0:
            door ^= 1
        if i % 97 == 0:
            mode = rng.choice([0, 1, 2])
        frames.append(bytes([door | (mode << 4), 0, 0, 0]))
    found = run(frames)
    flags = by_kind(found, "vlag")
    assert {(f.run.mask.bit_count()) for f in flags} == {1, 2}
    assert not by_kind(found, "waarde")
    enum = next(f for f in flags if f.run.mask.bit_count() == 2)
    assert set(enum.enum) <= {0, 1, 2}


def test_independent_flags_side_by_side_are_not_one_number():
    rng = random.Random(5)
    frames, a, b = [], 0, 0
    for _ in range(3000):
        if rng.random() < 0.01:
            a ^= 1
        if rng.random() < 0.012:
            b ^= 1
        frames.append(bytes([a << 1 | b, 0]))
    assert sorted(f.run.length for f in by_kind(run(frames), "vlag")) == [1, 1]


def test_too_few_frames_says_nothing():
    assert analyse(8, [0] * 64, 5, [1, 2, 3], None) == []


def test_all_constant_message_has_no_movement():
    found = run([bytes([1, 2, 3, 4])] * 200)
    assert found and all(f.kind == "constant" for f in found)


def test_counter_width_ignores_a_slow_value_above_it():
    frames = []
    for i in range(3000):
        slow = (i // 40) & 0x0F
        frames.append(bytes([0, slow << 4 | i % 16, 0, 0]))
    counters = by_kind(run(frames), "teller")
    assert [(c.run.start, c.run.length) for c in counters] == [(11, 4)]


def test_noise_byte_without_proof_is_marked_as_a_guess():
    rng = random.Random(9)
    found = run([bytes([0, 0, rng.randrange(256)]) for _ in range(1000)])
    chk = by_kind(found, "checksum")
    assert len(chk) == 1 and chk[0].confidence <= 0.5 and "niet bewezen" in chk[0].meaning


def test_sum_or_xor_of_one_moving_byte_is_a_mirror_not_a_checksum():
    payloads = Counter(bytes([i, 0, i]) for i in range(40))
    assert find_checksum(payloads, [2]) is None


def test_final_xor_of_crc_does_not_matter():
    payloads = Counter()
    for i in range(40):
        body = bytes([i, 7, 255 - i])
        payloads[body + bytes([crc8_j1850(body) ^ 0xF6])] += 1
    assert find_checksum(payloads, [3]) == (3, 40)


def test_run_numbering_matches_learned_extract_field():
    from autocan.session.learned import extract_field
    data = bytes([0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF0])
    big, little = int.from_bytes(data, "big"), swapped(int.from_bytes(data, "big"), 8)
    for start, length, order in [(7, 16, "big"), (12, 9, "big"), (5, 14, "big"), (0, 16, "little"), (13, 11, "little"), (63 - 7, 8, "little")]:
        r = make_run(start, length, order, 8)
        assert r is not None and r.raw(big, little) == extract_field(data, start, length, order)
    assert make_run(60, 8, "little", 8) is None


def test_chain_gives_dbc_start_bits():
    big = run_from_chain([(0, 5), (0, 4), (0, 3)], "big", 8)
    assert (big.start, big.length) == (5, 3)
    little = run_from_chain([(1, 0), (0, 7), (0, 6)], "little", 8)
    assert (little.start, little.length) == (6, 3)
