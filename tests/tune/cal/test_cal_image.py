"""ImageStore (sha256 + HMAC, stock rules, durability), apply_editset and diff_images."""
from __future__ import annotations

import hashlib
import json
import os
import stat

import pytest

from autocan.tune.image import MAX_IMAGE, ImageError, ImageStore, apply_editset, diff_images
from autocan.tune.model import Edit, EditSet
from autocan.tune.tables import read_table

from cal_helpers import STOCK_VALUES, caldef, ecu, image, stock_bytes

D = caldef()
T = {t.name: t for t in D.tables}


@pytest.fixture
def store(tmp_path):
    return ImageStore(tmp_path)


# ---- store ----------------------------------------------------------------------------------------------------------------
def test_import_writes_bin_meta_and_key(store, tmp_path):
    data = stock_bytes()
    img = store.import_image(data, ecu(), "import", "origineel")
    sha = hashlib.sha256(data).hexdigest()
    assert img.id == sha and img.size == len(data) and img.data == data
    d = tmp_path / "tune" / "images"
    assert (d / f"{sha}.bin").read_bytes() == data
    meta = json.loads((d / f"{sha}.json").read_text())
    assert meta["mac"] and meta["sha256"] == sha and meta["label"] == "origineel"
    key = tmp_path / "tune" / "images.key"
    assert key.exists() and key.parent != d
    if os.name == "posix":
        assert stat.S_IMODE(key.stat().st_mode) == 0o600
    assert not list(d.glob("*.tmp"))


def test_first_image_of_an_ecu_becomes_stock(store):
    a = store.import_image(stock_bytes(), ecu(), "autocan_read")
    b = store.import_image(stock_bytes()[:-1] + b"\x00", ecu(), "import")
    assert a.stock and not b.stock
    assert store.stock_for(ecu().key).id == a.id
    c = store.import_image(b"other ecu", ecu(serial="SER2"), "import")
    assert c.stock


def test_import_without_ecu_is_not_stock(store):
    img = store.import_image(b"abc", None, "import")
    assert not img.stock and img.ecu_key is None
    assert store.stock_for(None) is None


def test_reimport_attaches_ecu_and_becomes_stock(store):
    a = store.import_image(b"abc", None, "import")
    b = store.import_image(b"abc", ecu(), "import")
    assert b.id == a.id and b.stock and b.ecu_key == ecu().key


def test_reimport_is_idempotent(store):
    a = store.import_image(b"abc", ecu(), "import")
    b = store.import_image(b"abc", ecu(), "import")
    assert a.id == b.id and len(store.list()) == 1


@pytest.mark.parametrize("data,source", [(b"", "import"), (b"x", "edited"), (b"x", "bogus"), ("text", "import"),
                                         (b"x" * (MAX_IMAGE + 1), "import")])
def test_import_refusals(store, data, source):
    with pytest.raises(ImageError):
        store.import_image(data, None, source)


def test_label_is_sanitised(store):
    img = store.import_image(b"abc", None, "import", "a\x00b\nc" + "x" * 500)
    assert "\x00" not in img.label and len(img.label) <= 200


def test_get_detects_tampered_bin(store, tmp_path):
    img = store.import_image(b"abcdef", ecu(), "import")
    (tmp_path / "tune" / "images" / f"{img.id}.bin").write_bytes(b"abcdeX")
    with pytest.raises(ImageError, match="sha256"):
        store.get(img.id)
    assert store.verify(img.id) is False


def test_get_detects_tampered_meta(store, tmp_path):
    img = store.import_image(b"abcdef", None, "import")
    jp = tmp_path / "tune" / "images" / f"{img.id}.json"
    meta = json.loads(jp.read_text())
    meta["stock"] = True
    jp.write_text(json.dumps(meta))
    with pytest.raises(ImageError, match="HMAC"):
        store.get(img.id)
    assert store.list() == []           # invalid images are not listed


def test_handmade_image_with_recomputed_sha_is_refused(store, tmp_path):
    store.import_image(b"real", None, "import")          # creates key + folder
    data = b"forged"
    sha = hashlib.sha256(data).hexdigest()
    d = tmp_path / "tune" / "images"
    (d / f"{sha}.bin").write_bytes(data)
    (d / f"{sha}.json").write_text(json.dumps({"id": sha, "size": 6, "source": "import", "stock": True,
                                               "ecu_key": ecu().key, "mac": "0" * 64}))
    assert store.verify(sha) is False
    assert store.stock_for(ecu().key) is None


def test_other_key_invalidates(store, tmp_path):
    img = store.import_image(b"abc", None, "import")
    (tmp_path / "tune" / "images.key").write_bytes(os.urandom(32))
    assert store.verify(img.id) is False


def test_damaged_key_is_never_replaced(store, tmp_path):
    store.import_image(b"abc", None, "import")
    kp = tmp_path / "tune" / "images.key"
    kp.write_bytes(b"short")
    with pytest.raises(ImageError, match="beschadigd"):
        store.import_image(b"def", None, "import")
    assert kp.read_bytes() == b"short"


@pytest.mark.parametrize("bad", ["../../etc/passwd", "abc", "A" * 64, "", None])
def test_bad_ids_refused(store, bad):
    with pytest.raises(ImageError):
        store.get(bad)
    with pytest.raises(ImageError):
        store.delete(bad)


def test_list_has_no_data(store):
    store.import_image(b"abc", None, "import")
    store.import_image(b"def", None, "import")
    lst = store.list()
    assert len(lst) == 2 and all(i.data == b"" for i in lst)


def test_mark_stock_rules(store):
    a = store.import_image(b"aaaa", ecu(), "import")
    b = store.import_image(b"bbbb", ecu(), "import")
    with pytest.raises(ImageError):
        store.mark_stock(b.id, human=False)
    moved = store.mark_stock(b.id)
    assert moved.stock and not store.get(a.id).stock
    assert store.stock_for(ecu().key).id == b.id


def test_mark_stock_needs_ecu(store):
    a = store.import_image(b"aaaa", None, "import")
    with pytest.raises(ImageError, match="ECU"):
        store.mark_stock(a.id)
    assert store.mark_stock(a.id, ecu_key=ecu().key).stock


def test_mark_stock_refuses_other_ecu(store):
    a = store.import_image(b"aaaa", ecu(), "import")
    with pytest.raises(ImageError):
        store.mark_stock(a.id, ecu_key=ecu(serial="X").key)


def test_edited_image_can_never_be_stock(store):
    base = store.import_image(stock_bytes(), ecu(), "import")
    es = EditSet([Edit("Torque limit", 0, 5, 420.0)], profile="koppel")
    new = store.save_edited(base.id, es, apply_editset(base, D, es))
    assert new.source == "edited" and new.parent == base.id and not new.stock and new.ecu_key == base.ecu_key
    with pytest.raises(ImageError, match="bewerkt"):
        store.mark_stock(new.id)
    meta = store.meta(new.id)
    assert meta["edits"][0]["table"] == "Torque limit" and meta["profile"] == "koppel" and "mac" not in meta


def test_save_edited_checks(store):
    base = store.import_image(b"abcd", ecu(), "import")
    with pytest.raises(ImageError):
        store.save_edited(base.id, EditSet(), b"abc")       # size differs
    with pytest.raises(ImageError):
        store.save_edited("0" * 64, EditSet(), b"abcd")      # unknown base
    same = store.save_edited(base.id, EditSet(), b"abcd")    # no-op returns the existing (stock) image
    assert same.id == base.id and same.stock


def test_delete_rules(store, tmp_path):
    a = store.import_image(b"aaaa", ecu(), "import")
    b = store.import_image(b"bbbb", ecu(), "import")
    with pytest.raises(ImageError, match="stock"):
        store.delete(a.id)
    store.delete(b.id)
    assert not (tmp_path / "tune" / "images" / f"{b.id}.bin").exists()
    with pytest.raises(ImageError):
        store.get(b.id)


# ---- apply ---------------------------------------------------------------------------------------------------------------
def test_apply_changes_only_edited_cells():
    img = image()
    es = EditSet([Edit("Torque limit", 0, 5, 420.0), Edit("Boost target", 1, 3, 147.0)])
    new = apply_editset(img, D, es)
    out = image(new)
    assert read_table(out, T["Torque limit"]).values[0][5] == pytest.approx(420.0)
    assert read_table(out, T["Boost target"]).values[1][3] == pytest.approx(147.0)
    for name, vals in STOCK_VALUES.items():
        got = read_table(out, T[name]).values
        for r, row in enumerate(vals):
            for c, v in enumerate(row):
                if (name, r, c) not in (("Torque limit", 0, 5), ("Boost target", 1, 3)):
                    assert got[r][c] == pytest.approx(v)
    changed = [i for i in range(len(new)) if new[i] != img.data[i]]
    assert changed and all(0x000 <= i < 0x010 or 0x080 <= i < 0x0A0 for i in changed)
    assert img.data == stock_bytes()     # input untouched


@pytest.mark.parametrize("edit,match", [
    (Edit("Nope", 0, 0, 1.0), "bestaat niet"),
    (Edit("Torque limit", 0, 8, 1.0), "buiten"),
    (Edit("Torque limit", 0, 0, float("nan")), "Ongeldige"),
    (Edit("EGR duty base", 0, 0, 1.0), "verboden"),
    (Edit("Lambda sensor monitor enable", 0, 0, 0.0), "verboden"),
    (Edit("Torque limit", 0, 0, 1e9), "past niet"),
])
def test_apply_refusals(edit, match):
    with pytest.raises(ImageError, match=match):
        apply_editset(image(), D, EditSet([edit]))


def test_apply_refuses_duplicate_cell():
    with pytest.raises(ImageError, match="dubbel"):
        apply_editset(image(), D, EditSet([Edit("Torque limit", 0, 0, 1.0), Edit("Torque limit", 0, 0, 2.0)]))


def test_apply_empty_image():
    with pytest.raises(ImageError):
        apply_editset(image(b""), D, EditSet([Edit("Torque limit", 0, 0, 1.0)]))


# ---- diff ----------------------------------------------------------------------------------------------------------------
def test_diff_with_definition():
    a = image()
    es = EditSet([Edit("Torque limit", 0, 5, 420.0)])
    b = image(apply_editset(a, D, es), stock=False)
    out = diff_images(a, b, D)
    assert len(out) == 1
    item = out[0]
    assert item["kind"] == "tabel" and item["table"] == "Torque limit" and item["category"] == "koppel"
    assert item["forbidden"] is None
    cell = item["cells"][0]
    assert (cell["row"], cell["col"]) == (0, 5) and cell["delta"] == pytest.approx(20.0) and cell["pct"] == pytest.approx(5.0)


def test_diff_reports_bytes_outside_tables_and_forbidden_changes():
    a = image()
    raw = bytearray(a.data)
    raw[0x800] ^= 0xFF               # outside every table
    raw[0x150] = 99                  # EGR table changed by an outside tool
    b = image(bytes(raw), stock=False)
    out = diff_images(a, b, D)
    kinds = {o["kind"] for o in out}
    assert kinds == {"tabel", "bytes"}
    egr = [o for o in out if o["kind"] == "tabel"][0]
    assert egr["table"] == "EGR duty base" and egr["forbidden"]
    by = [o for o in out if o["kind"] == "bytes"][0]
    assert by["offset"] == 0x800 and by["length"] == 1 and by["outside_tables"]


def test_diff_without_definition_merges_ranges():
    a = image(bytes(64))
    raw = bytearray(64)
    raw[3:6] = b"\x01\x02\x03"
    raw[10] = 1
    out = diff_images(a, image(bytes(raw)))
    assert [(o["offset"], o["length"]) for o in out] == [(3, 3), (10, 1)]
    assert out[0]["b"] == "010203"


def test_diff_size_difference():
    out = diff_images(image(bytes(10)), image(bytes(12)))
    assert out[0]["kind"] == "grootte"


def test_diff_identical_is_empty():
    assert diff_images(image(), image(), D) == []
