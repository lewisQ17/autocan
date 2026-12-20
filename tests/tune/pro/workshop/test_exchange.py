"""Signed .autocan-tune package: round trip, tampering, wrong passphrase, hostile zips, import rules."""
from __future__ import annotations

import io
import json
import zipfile

import pytest

from autocan.session.errors import BadRequest
from autocan.tune.image import ImageStore
from autocan.tune.pro import exchange as ex

PASS = "gedeelde wachtzin 42"
IMG = bytes(range(256)) * 64


def pkg(**kw):
    return ex.build_package(images=[{"name": "stage1 beeld", "data": IMG, "label": "stage1"}], passphrase=PASS,
                            edits=[{"table": "Laaddruk", "row": 1, "col": 2, "value": 150.5, "reason": "test"}],
                            ecu_key="mm10ja:hw:sw:1", sender="Garage Kees", note="voor de testrit", **kw)


def rezip(data, fn):
    src = zipfile.ZipFile(io.BytesIO(data))
    items = {i.filename: src.read(i) for i in src.infolist()}
    fn(items)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for k, v in items.items():
            z.writestr(k, v)
    return out.getvalue()


def test_roundtrip_and_summary():
    v = ex.verify_package(pkg(), PASS)
    m = v["manifest"]
    assert m["test_status"] == "niet getest op een echte auto" and m["sender"] == "Garage Kees" and len(m["edits"]) == 1
    f = m["files"][0]
    assert v["files"][f["path"]] == IMG and f["path"].startswith("images/")
    s = ex.summary(v)
    assert s["signature_ok"] and s["sender_claim"] == "Garage Kees" and "niet wie de afzender is" in s["signature_nl"]


def test_wrong_passphrase_and_short_passphrase():
    with pytest.raises(BadRequest, match="handtekening klopt niet"):
        ex.verify_package(pkg(), "andere wachtzin 99")
    with pytest.raises(BadRequest, match="minstens"):
        ex.verify_package(pkg(), "kort")
    with pytest.raises(BadRequest):
        ex.build_package(images=[{"name": "a", "data": IMG}], passphrase="kort")


def test_tamper_manifest_image_extra_missing():
    data = pkg()
    name = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("manifest.json"))["files"][0]["path"]
    with pytest.raises(BadRequest, match="handtekening klopt niet"):
        ex.verify_package(rezip(data, lambda d: d.__setitem__("manifest.json", d["manifest.json"].replace(b"Kees", b"Piet"))), PASS)
    with pytest.raises(BadRequest, match="sha256"):
        ex.verify_package(rezip(data, lambda d: d.__setitem__(name, IMG[:-1] + b"\x00")), PASS)
    with pytest.raises(BadRequest, match="niet in het manifest"):
        ex.verify_package(rezip(data, lambda d: d.__setitem__("images/extra.bin", b"x")), PASS)
    with pytest.raises(BadRequest, match="niet ondertekend"):
        ex.verify_package(rezip(data, lambda d: d.pop("signature.json")), PASS)
    with pytest.raises(BadRequest, match="zit niet|ongeldig|niet in het pakket"):
        ex.verify_package(rezip(data, lambda d: d.pop(name)), PASS)


def test_hostile_zips():
    for bad in (b"", b"not a zip", b"PK\x05\x06" + b"\x00" * 18):
        with pytest.raises(BadRequest):
            ex.verify_package(bad, PASS)
    evil = rezip(pkg(), lambda d: d.__setitem__("../../etc/passwd", b"x"))
    with pytest.raises(BadRequest, match="niet toegestane"):
        ex.verify_package(evil, PASS)
    sigswap = rezip(pkg(), lambda d: d.__setitem__("signature.json", json.dumps(
        {**json.loads(d["signature.json"]), "iterations": 1}).encode()))
    with pytest.raises(BadRequest, match="algoritme"):
        ex.verify_package(sigswap, PASS)
    bomb = io.BytesIO()
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", b"\x00" * (ex.MAX_MANIFEST + 10))
    with pytest.raises(BadRequest, match="te groot"):
        ex.verify_package(bomb.getvalue(), PASS)


def test_import_stores_images_never_stock_never_applied(tmp_path):
    store = ImageStore(tmp_path)
    res = ex.import_package(ex.verify_package(pkg(), PASS), store, defs=None)
    assert res["applied"] is False and len(res["images"]) == 1 and res["edits"][0]["table"] == "Laaddruk"
    img = store.get(res["images"][0]["id"])
    assert img.data == IMG and img.stock is False and img.ecu_key is None and "Garage Kees" in img.label


def test_definition_included_and_bad_definition_is_a_warning(tmp_path):
    class Defs:
        def import_def(self, data, name):
            raise ValueError("kapot")

    data = ex.build_package(images=[{"name": "a", "data": IMG}], definition={"name": "d.json", "data": b"{}"}, passphrase=PASS)
    v = ex.verify_package(data, PASS)
    assert any(f["role"] == "definition" for f in v["manifest"]["files"])
    res = ex.import_package(v, ImageStore(tmp_path), Defs())
    assert len(res["images"]) == 1 and res["definition"] is None and "kon niet gelezen" in res["warnings"][0]


def test_bad_edits_refused():
    for e in ([{"table": "t", "row": -1, "col": 0, "value": 1}], [{"table": "t", "row": 0, "col": 0, "value": "x"}], ["x"]):
        with pytest.raises(BadRequest):
            ex.build_package(images=[{"name": "a", "data": IMG}], passphrase=PASS, edits=e)
