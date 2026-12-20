import binascii
import json
import random
import zlib

import pytest

from autocan.tune import checksum as ck
from autocan.tune import checksum_find as cf
from autocan.tune import owner_checksum as oc
from autocan.tune.checksum import ChecksumError

from ._img import SIZE, make_image, put

FAM = "testfam_v7"
S, E = 0x4000, 0x8000


def _images():
    out = []
    for seed in (1, 2, 3):
        b = make_image(seed)
        put(b, E - 4, zlib.crc32(bytes(b[S:E - 4])), 4, "be")
        put(b, SIZE - 2, binascii.crc_hqx(bytes(b[:SIZE - 2]), 0xFFFF), 2, "le")   # outer sum covers the inner one
        out.append(bytes(b))
    return out


def _hyps():
    return [{"algorithm": "crc32", "start": S, "end": E - 4, "store_at": E - 4, "order": "be", "transform": "none"},
            {"algorithm": "crc16_ccitt_false", "start": 0, "end": SIZE - 2, "store_at": SIZE - 2, "order": "le",
             "transform": "none"}]


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    for p in list(ck.plugins()):
        if p["name"].startswith("eigen-"):
            ck.unregister(p["name"])


def test_define_checks_every_image():
    d = oc.define(_hyps(), family=FAM, name="mijn-ecu", images=_images())
    assert d["family"] == FAM and len(d["regions"]) == 2 and d["evidence"]["images"] == 3
    bad = bytearray(_images()[0])
    bad[S + 10] ^= 1
    with pytest.raises(ChecksumError):
        oc.define(_hyps(), family=FAM, name="mijn-ecu", images=[bad])


def test_define_refuses_store_inside_signature():
    b = bytearray(make_image(1))
    b[0x8000:0x8100] = random.Random(7).randbytes(256)
    put(b, 0x8000, zlib.crc32(bytes(b[S:E])), 4, "be")
    with pytest.raises(ChecksumError, match="handtekening"):
        oc.define([{"algorithm": "crc32", "start": S, "end": E, "store_at": 0x8000, "order": "be",
                    "transform": "none"}], family=FAM, name="x", images=[bytes(b)])


def test_define_refuses_family_with_builtin_plugin():
    with pytest.raises(ChecksumError):
        oc.define(_hyps(), family="sim", name="x", images=_images())


def test_define_refuses_unknown_algorithm_or_bad_name():
    h = _hyps()[:1]
    h[0]["algorithm"] = "rsa2048"
    with pytest.raises(ChecksumError):
        oc.define(h, family=FAM, name="x", images=_images())
    with pytest.raises(ChecksumError):
        oc.define(_hyps(), family=FAM, name="../evil", images=_images())


def test_save_is_human_only(tmp_path):
    d = oc.define(_hyps(), family=FAM, name="mijn-ecu", images=_images())
    for who in (False, None, 1, "true"):
        with pytest.raises(ChecksumError):
            oc.save(tmp_path, d, is_human=who)
    assert not (tmp_path / "tune" / "checksums").exists() or not list((tmp_path / "tune" / "checksums").iterdir())


def _saved(tmp_path):
    d = oc.define(_hyps(), family=FAM, name="mijn-ecu", images=_images())
    return oc.save(tmp_path, d, is_human=True)


def test_save_load_register_verify_fix(tmp_path):
    info = _saved(tmp_path)
    assert len(info["sha256"]) == 64 and info["file"] == "mijn-ecu.json"
    loaded, errors = oc.load_all(tmp_path, approved={info["file"]: info["sha256"]})
    assert errors == [] and loaded == ["eigen-mijn-ecu"]
    p = ck.for_family(FAM)
    assert p is not None and p.name == "eigen-mijn-ecu" and p.verifies
    img = _images()[1]
    assert p.verify(img) and ck.status(img, FAM)["ok"]
    edited = bytearray(img)
    edited[S + 100] ^= 0x20                   # the owner edits a map
    assert not p.verify(bytes(edited))
    fixed = p.fix(bytes(edited))
    assert p.verify(fixed)
    changed = [i for i, (a, b) in enumerate(zip(edited, fixed)) if a != b]
    spans = p.output_spans(SIZE)
    assert sorted(spans) == [(E - 4, E), (SIZE - 2, SIZE)]
    assert all(any(a <= i < b for a, b in spans) for i in changed)


def test_tampered_file_is_not_loaded(tmp_path):
    info = _saved(tmp_path)
    f = tmp_path / "tune" / "checksums" / info["file"]
    data = json.loads(f.read_text())
    data["regions"][0]["store_at"] = 0
    f.write_text(json.dumps(data))
    loaded, errors = oc.load_all(tmp_path, approved={info["file"]: info["sha256"]})
    assert loaded == [] and errors and "sha256" in errors[0].lower()
    assert ck.for_family(FAM) is None


def test_nothing_loads_without_approval(tmp_path):
    _saved(tmp_path)
    assert oc.load_all(tmp_path, approved=None) == ([], [])
    loaded, errors = oc.load_all(tmp_path, approved={})
    assert loaded == [] and errors


def test_reload_replaces_owner_plugin_not_builtin(tmp_path):
    info = _saved(tmp_path)
    oc.load_all(tmp_path, approved={info["file"]: info["sha256"]})
    oc.load_all(tmp_path, approved={info["file"]: info["sha256"]})     # idempotent reload
    assert [p["name"] for p in ck.plugins()].count("eigen-mijn-ecu") == 1

    class Fake:
        name = "sim"
        families = ("x",)
        verifies = True
        owner = True

        def verify(self, d):
            return True

        def fix(self, d):
            return d
    with pytest.raises(ChecksumError):
        ck.register_owner(Fake())


def test_finder_output_feeds_define():
    res = cf.find(_images(), budget_s=60)
    strong = [h for h in res["hypotheses"] if h["sterk"]]
    picks = [h for h in strong if (h["algorithm"], h["store_at"]) in (("crc32", E - 4), ("crc16_ccitt_false", SIZE - 2))]
    assert len(picks) >= 2
    d = oc.define(picks, family=FAM, name="uit-zoeker", images=_images())
    assert len(d["regions"]) >= 2
