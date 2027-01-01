"""The backup of everything: nothing secret goes in, and a file from elsewhere can do no harm."""
import io
import json
import os
import stat
import zipfile

import pytest

from autocan.session.errors import BadRequest
from autocan.tune.flash import FlashBackups
from autocan.tune.image import ImageStore
from autocan.tune.model import EcuIdent
from autocan.v9.program import backup as B
from autocan.v9.program.startup import DataFolder


def fill(home):
    def put(rel, text):
        p = home / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
    put("garage.json", '{"cars": [{"id": "a", "name": "Mijn auto"}]}')
    put("scripts/lamp.script", 'elke 5s\n  log "x"\n')
    put("scripts/_state.json", '{"enabled": {"lamp": true}}')
    put("scripts/_approved.json", '{"lamp": "00"}')
    put("integrations.json", '{"mqtt": {"enabled": true, "host": "huis"}}')
    put("integrations.secret.json", '{"mqtt": "GEHEIM-1"}')
    put("lan_devices.json", '{"d": "GEHEIM-2"}')
    put("agent/state.json", '{"tokens": ["GEHEIM-3"]}')
    put("tune/plugins/keys/mijn.py", "GEHEIM_4 = 1")
    put("iets/nieuws.json", '{"diep": [{"token": "GEHEIM-5"}]}')
    put("tune/plugins/lezer.py", "PLUGINS = []")
    put("recordings/rit.jsonl", "{}\n" * 50)
    put("analyse-cache/x", "tijdelijk")
    return put


def remake(src, dst, change=None, extra=None, manifest=None):
    """The same zip with something changed: what a broken or hostile file looks like."""
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w") as b:
        for i in a.infolist():
            data = a.read(i)
            if i.filename == B.MANIFEST and manifest:
                m = json.loads(data)
                manifest(m)
                data = json.dumps(m).encode()
            if change and i.filename in change:
                data = change[i.filename]
            b.writestr(i.filename, data)
        for name, data in (extra or {}).items():
            b.writestr(name, data)
    return dst


def test_nothing_secret_is_in_the_file_and_it_says_so(home):
    fill(home)
    res = B.create(home)
    raw = (home / B.DIR / res["name"]).read_bytes()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = set(z.namelist())
        everything = b"".join(z.read(n) for n in names)
    assert b"GEHEIM" not in everything and res["code"].encode() not in everything
    assert {"gegevens/garage.json", "gegevens/scripts/lamp.script", "gegevens/tune/plugins/lezer.py", "gegevens/recordings/rit.jsonl"} <= names
    assert set(res["left_out"]["geheim"]) == {"integrations.secret.json", "lan_devices.json", "agent/state.json", "tune/plugins/keys/mijn.py", "iets/nieuws.json"}
    assert "scripts/_approved.json" in res["left_out"]["toestemming"]
    assert not any("analyse-cache" in n for n in names)
    if os.name != "nt":
        assert stat.S_IMODE((home / B.DIR / res["name"]).stat().st_mode) == 0o600
    assert "gegevens/recordings/rit.jsonl" not in zipfile.ZipFile(home / B.DIR / B.create(home, recordings=False)["name"]).namelist()


def test_links_are_not_followed(home, tmp_path):
    fill(home)
    (tmp_path / "buiten.txt").write_text("PRIVE")
    (home / "link.txt").symlink_to(tmp_path / "buiten.txt")
    (home / "map").symlink_to(tmp_path, target_is_directory=True)
    res = B.create(home)
    assert not any("buiten" in n or n.endswith("link.txt") for n in zipfile.ZipFile(home / B.DIR / res["name"]).namelist())


def test_back_on_a_new_computer(home, tmp_path, monkeypatch):
    fill(home)
    res = B.create(home)
    new = tmp_path / "nieuw"
    new.mkdir()
    (new / "garage.json").write_text('{"cars": []}')
    (new / "alleen-hier.json").write_text("{}")
    (new / "noodstop.json").write_text('{"on": true}')
    plan = B.stage(new, home / B.DIR / res["name"])
    assert json.loads((new / "garage.json").read_text()) == {"cars": []}, "nothing changes before the next start"
    monkeypatch.setenv("AUTOCAN_HOME", str(new))
    with DataFolder(new) as d:
        assert d.restored["ok"] and d.restored["files"] == plan["files"]
        before = d.restored["before"]
    assert "Mijn auto" in (new / "garage.json").read_text()
    assert (new / "alleen-hier.json").exists() and (new / "noodstop.json").exists()
    assert not (new / "scripts/_state.json").exists(), "a restored script is off until the human switches it on"
    assert json.loads((new / "integrations.json").read_text())["mqtt"]["enabled"] is False
    assert json.loads(zipfile.ZipFile(new / B.DIR / before).read("gegevens/garage.json")) == {"cars": []}, "what was there is kept"
    assert B.pending(new) is None and not (new / B.STAGE).exists()
    with DataFolder(new) as d:
        assert d.restored is None


def test_a_restore_that_was_cut_off_goes_on(home, tmp_path):
    fill(home)
    res = B.create(home)
    new = tmp_path / "nieuw"
    new.mkdir()
    B.stage(new, home / B.DIR / res["name"])
    os.replace(new / B.STAGE / "gegevens/garage.json", new / "garage.json")            # the power went after the first file
    out = B.apply_pending(new)
    assert out["ok"] and (new / "scripts/lamp.script").exists() and "Mijn auto" in (new / "garage.json").read_text()
    (new / B.STAGE / "gegevens").mkdir(parents=True)                                     # unpacking itself was cut off: nothing was promised
    assert B.apply_pending(new) is None and not (new / B.STAGE).exists()


def test_ecu_images_need_the_code_on_another_computer(home, tmp_path):
    fill(home)
    image = ImageStore(home).import_image(b"\x01\x02" * 2048, label="origineel")
    rec = FlashBackups(home).save(EcuIdent(0x7E0, family="sim", serial="S1", hardware="H1", software="W1"), b"\xaa" * 4096)
    res = B.create(home)
    assert res["signed"] == 2
    src = home / B.DIR / res["name"]
    same = B.stage(home, src)
    assert same["needs_code"] == 0, "on this computer the signatures still hold"
    B.cancel(home)

    new = tmp_path / "nieuw"
    new.mkdir()
    assert B.stage(new, src)["needs_code"] == 2
    B.apply_pending(new)
    assert "HMAC" in FlashBackups(new).integrity(rec["id"]), "without the code AutoCAN does not trust it"
    with pytest.raises(BadRequest, match="herstelcode"):
        B.stage(new, src, "AAAA-BBBB-CCCC-DDDD")
    assert B.pending(new) is None
    got = B.stage(new, src, res["code"].lower())
    assert got["resign"] >= 1 and got["needs_code"] == 0
    B.apply_pending(new)
    assert FlashBackups(new).integrity(rec["id"]) is None
    assert ImageStore(new).get(image.id).label == "origineel"


def test_a_settings_backup_can_be_put_back_in_the_car_after_moving(home, tmp_path):
    """The copy of a settings block is only written to a car when its signature holds: with the code it does, without it stays readable only."""
    from autocan.session.coding import CodingManager

    def signer(folder):
        m = CodingManager.__new__(CodingManager)
        m._dir = folder / "backups"
        return m
    rec = {"id": "b1", "vin": "ZARTE5T0000000000", "module": "bcm", "did": "F1A0", "data": "0102"}
    (home / "backups").mkdir()
    (home / "backups/b1.json").write_text(json.dumps({**rec, "mac": signer(home)._mac(rec)}))
    res = B.create(home)
    assert res["signed"] == 1
    new = tmp_path / "nieuw"
    new.mkdir()
    for code, holds in ((None, False), (res["code"], True)):
        B.stage(new, home / B.DIR / res["name"], code)
        B.apply_pending(new)
        got = json.loads((new / "backups/b1.json").read_text())
        assert (got.pop("mac") == signer(new)._mac(got)) is holds and got["data"] == "0102"


def test_a_changed_image_is_never_signed_even_with_the_code(home, tmp_path):
    fill(home)
    rec = FlashBackups(home).save(EcuIdent(0x7E0, family="sim", serial="S1", hardware="H1", software="W1"), b"\xaa" * 64)
    res = B.create(home)
    bad = remake(home / B.DIR / res["name"], tmp_path / "x.zip", {f"gegevens/tune/backups/{rec['id']}.bin": b"\xbb" * 64})
    new = tmp_path / "nieuw"
    new.mkdir()
    with pytest.raises(BadRequest, match="beschadigd"):
        B.stage(new, bad, res["code"])
    import hashlib

    def follow(m):                                            # a forger also repairs the list: then the code no longer fits
        next(f for f in m["files"] if f["path"].endswith(".bin"))["sha256"] = hashlib.sha256(b"\xbb" * 64).hexdigest()
    worse = remake(bad, tmp_path / "y.zip", manifest=follow)
    with pytest.raises(BadRequest, match="herstelcode"):
        B.stage(new, worse, res["code"])
    assert B.stage(new, worse)["needs_code"] >= 1


@pytest.mark.parametrize("path", ["../weg.json", "/etc/x", "a/../../b", "a\\b", "C:/x", "a//b", "con", "a/nul.txt", "x ", "a/.", "a\x00b", ""])
def test_a_path_that_leaves_the_folder_is_refused(home, tmp_path, path):
    fill(home)
    src = home / B.DIR / B.create(home)["name"]

    def point(m):
        m["files"][0] = {**m["files"][0], "path": path}
    with pytest.raises(BadRequest):
        B.check(remake(src, tmp_path / "x.zip", manifest=point, extra={"gegevens/" + path: b"x"}))


def test_other_hostile_files_are_refused(home, tmp_path):
    fill(home)
    src = home / B.DIR / B.create(home)["name"]
    with pytest.raises(BadRequest, match="inhoudslijst staan"):
        B.check(remake(src, tmp_path / "a.zip", extra={"gegevens/extra.json": b"x"}))
    with pytest.raises(BadRequest, match="grootte"):
        B.check(remake(src, tmp_path / "b.zip", {"gegevens/garage.json": b"korter"}))
    with pytest.raises(BadRequest, match="nieuwere versie"):
        B.check(remake(src, tmp_path / "c.zip", manifest=lambda m: m.update(v=99)))
    with pytest.raises(BadRequest):
        B.check(remake(src, tmp_path / "d.zip", manifest=lambda m: m["files"].append(dict(m["files"][0], path=m["files"][0]["path"].upper()))))
    (tmp_path / "e.zip").write_bytes(b"geen zip")
    with pytest.raises(BadRequest):
        B.check(tmp_path / "e.zip")
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(tmp_path / "f.zip", "w") as b:
        for i in a.infolist():
            z = zipfile.ZipInfo(i.filename)
            if i.filename.endswith("garage.json"):
                z.external_attr = (stat.S_IFLNK | 0o777) << 16
            b.writestr(z, a.read(i))
    with pytest.raises(BadRequest, match="snelkoppeling"):
        B.check(tmp_path / "f.zip")


def test_permissions_in_a_foreign_file_are_skipped(home, tmp_path):
    fill(home)
    src = home / B.DIR / B.create(home)["name"]
    import hashlib
    evil = b'{"lamp": "11"}'

    def add(m):
        m["files"].append({"path": "scripts/_approved.json", "size": len(evil), "sha256": hashlib.sha256(evil).hexdigest()})
    plan = B.stage(tmp_path, remake(src, tmp_path / "x.zip", manifest=add, extra={"gegevens/scripts/_approved.json": evil}))
    assert plan["skipped"] == 1
    B.apply_pending(tmp_path)
    assert not (tmp_path / "scripts/_approved.json").exists()


def test_a_link_in_the_data_folder_does_not_lead_out(home, tmp_path):
    fill(home)
    src = home / B.DIR / B.create(home)["name"]
    new, outside = tmp_path / "nieuw", tmp_path / "buiten"
    new.mkdir(), outside.mkdir()
    (new / "scripts").symlink_to(outside, target_is_directory=True)
    B.stage(new, src)
    out = B.apply_pending(new)
    assert not out["ok"] and "scripts/lamp.script" in out["failed"] and not list(outside.iterdir())


def test_only_the_last_ones_are_kept(home, monkeypatch):
    fill(home)
    names = []
    for i in range(5):
        monkeypatch.setattr(B.time, "strftime", lambda _f, i=i: f"2026010{i}-000000")
        names.append(B.create(home)["name"])
        os.utime(home / B.DIR / names[-1], (i, i))
    assert [x["name"] for x in B.listing(home)] == names[:-B.KEEP - 1:-1]


async def test_the_screen_makes_and_puts_back(app, home):
    fill(home)
    assert (await app("GET", "backup"))["files"] >= 3
    await app("GET", "backup", status=403, headers={})
    await app("POST", "backup/make", {}, status=403, headers={})
    started = await app("POST", "backup/make", {"recordings": True})
    res = await app.job(started)
    assert "code" not in res, "a job result goes to every open screen"
    code = (await app("GET", f"backup/code/{started['id']}"))["code"]
    assert code and (await app("GET", f"backup/code/{started['id']}"))["code"] is None
    data = await app("GET", f"backup/file/{res['name']}", raw=True)
    await app("GET", "backup/file/..%2Fsettings.json", status=404)
    seen = await app("POST", "backup/check", data=data)
    assert seen["files"] == res["files"] and seen["left_out"]["geheim"]
    await app("POST", "backup/check", data=b"rommel", status=400)
    seen = await app("POST", "backup/check", data=data)
    got = await app("POST", "backup/pending", {"id": seen["id"], "code": code})
    assert got["pending"]["files"] == res["files"] and not list((home / B.DIR).glob("*.part"))
    assert (await app("GET", "backup"))["pending"]
    assert (await app("DELETE", "backup/pending"))["pending"] is None
    await app("POST", "backup/pending", {"id": res["name"]})
    assert (await app("DELETE", f"backup/file/{res['name']}"))["items"] == []


def _put(home, rel, text):
    p = home / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def test_an_invoice_that_was_sent_from_here_is_never_replaced(tmp_path):
    old, new = tmp_path / "oud", tmp_path / "nieuw"
    for h, who in ((old, "A"), (new, "B")):
        _put(h, "garagewerk/documenten/F2027-0001.json", json.dumps({"no": "F2027-0001", "who": who}))
        _put(h, "garagewerk/werk.json", json.dumps({"who": who}))
    _put(old, "settings.json", '{"theme": "light"}')
    zip_ = old / B.DIR / B.create(old)["name"]
    ready = B.stage(new, zip_)
    assert ready["clash"] == ["F2027-0001"]
    assert B.apply_pending(new)["ok"]
    assert json.loads((new / "garagewerk/documenten/F2027-0001.json").read_text())["who"] == "B"
    assert json.loads((new / "garagewerk/werk.json").read_text())["who"] == "B" and "light" in (new / "settings.json").read_text()


def test_the_same_invoice_that_cannot_be_changed_is_no_failure_and_a_changed_script_stays_off(tmp_path):
    doc = _put(tmp_path, "garagewerk/documenten/F2027-0001.json", '{"no": "F2027-0001"}')
    doc.chmod(0o444)
    _put(tmp_path, "scripts/rit.script", "oude tekst")
    _put(tmp_path, "scripts/zelfde.script", "zelfde")
    zip_ = tmp_path / B.DIR / B.create(tmp_path)["name"]
    _put(tmp_path, "scripts/rit.script", "nieuwe tekst")
    _put(tmp_path, "scripts/_state.json", '{"enabled": {"rit": true, "zelfde": true}}')
    assert B.stage(tmp_path, zip_)["clash"] == []
    got = B.apply_pending(tmp_path)
    assert got["ok"] and got["failed"] == [] and (tmp_path / "scripts/rit.script").read_text() == "oude tekst"
    assert json.loads((tmp_path / "scripts/_state.json").read_text())["enabled"] == {"rit": False, "zelfde": True}


def test_capitals_do_not_get_around_a_rule(tmp_path):
    """On Windows and most Macs `Scripts/RIT.script` is the same file as `scripts/rit.script`."""
    for rel in ("Scripts/_APPROVED.json", "\u017fcripts/_state.json", "Agent/x.json", "Meldingen.SECRET.json"):
        assert B.why_left_out(rel), rel
    doc = _put(tmp_path, "garagewerk/documenten/F2027-0001.json", "{}")
    assert B._other_invoice(doc, "GarageWerk/Documenten/f2027-0001.JSON", "0" * 64)
    _put(tmp_path, "scripts/_state.json", '{"enabled": {"Rit": true}}')
    B._scripts_off(tmp_path, [B._SCRIPT.match(B.plain("Scripts/RIT.script"))[1]])
    assert json.loads((tmp_path / "scripts/_state.json").read_text())["enabled"] == {"Rit": False}
