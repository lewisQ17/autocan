"""Replay of the recorded Python behaviour against the Rust extension `autocan_native` (native/).

`tests/native/cases/*.jsonl.gz` hold cases recorded from the original Python functions (seeded, synthetic inputs; no real
data) before they were replaced by Rust. Every case must give the same result, or the same exception type and message.
Never edit a recording to hide a mismatch. Run on its own: tests/native/replay.sh
"""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

import autocan_native

CASES = Path(__file__).parent / "cases"


def _dec(v):
    if isinstance(v, dict) and "$bytes" in v:
        return bytes(v["$bytes"])
    if isinstance(v, dict) and "$float" in v:
        return float(v["$float"])
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def _load(name):
    with gzip.open(CASES / name, "rt", encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


@pytest.mark.parametrize("name", sorted(p.name for p in CASES.glob("*.jsonl.gz")))
def test_every_recorded_case_matches(name):
    cases = _load(name)
    assert cases
    bad = []
    for c in cases:
        fn = getattr(autocan_native, c["fn"])
        args = [_dec(a) for a in c["args"]]
        try:
            got = ("ok", fn(*args))
        except Exception as e:  # noqa: BLE001 - the recording stores the exception as "Type: message"
            got = ("error", f"{type(e).__name__}: {e}")
        want = ("ok", _dec(c["ok"])) if "ok" in c else ("error", c["error"])
        if got != want:
            bad.append((c["fn"], c["args"], got, want))
    assert not bad, f"{len(bad)}/{len(cases)} cases differ, first: {bad[0]}"


def test_omitted_padding_defaults_to_0xAA_like_the_original():
    assert autocan_native.encode_single(b"\x22\xf1") == b"\x02\x22\xf1" + b"\xaa" * 5
    assert autocan_native.segment(bytes(range(9)))[1] == b"\x21\x06\x07\x08" + b"\xaa" * 4
    assert autocan_native.encode_single(b"\x22\xf1", 8, None) == b"\x02\x22\xf1"
