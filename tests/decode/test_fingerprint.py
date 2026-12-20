from __future__ import annotations

from pathlib import Path

from autocan.decode.fingerprint import DbcCatalog, default_dirs, parse_ids, split_id


def write(d: Path, name: str, rows: list[tuple[int, int]]) -> None:
    text = "\n".join(f"BO_ {i} M_{i}: {l} XXX\n SG_ A : 0|8@1+ (1,0) [0|255] \"\" XXX\n" for i, l in rows)
    (d / f"{name}.dbc").write_text('VERSION ""\n\nBU_: XXX\n\n' + text, encoding="utf-8")


def seen(rows, bus=0):
    return {(bus, i, i > 0x7FF): l for i, l in rows}


def test_extended_ids_with_and_without_flag():
    assert split_id(0x80000000 | 0x1E36001E) == (0x1E36001E, True)
    assert split_id(0x1E36001E) == (0x1E36001E, True)
    assert split_id(0x123) == (0x123, False)
    assert parse_ids("BO_ 3221225472 VECTOR__INDEPENDENT_SIG_MSG: 0 XXX\nBO_ 256 A: 8 X") == {(256, False): 8}


def test_right_dbc_wins_and_lengths_count(tmp_path):
    a = [(0x100 + i, 8) for i in range(12)]
    b = [(0x100 + i, 4) for i in range(12)]
    write(tmp_path, "juist", a)
    write(tmp_path, "fout", b)
    m = DbcCatalog([tmp_path]).best(seen(a))[0]
    assert m.name == "juist" and m.hits == 12 and m.certain


def test_too_few_matches_is_no_match(tmp_path):
    write(tmp_path, "klein", [(0x100, 8), (0x101, 8), (0x102, 8)])
    assert DbcCatalog([tmp_path]).best(seen([(0x100, 8), (0x101, 8), (0x102, 8), (0x300, 8)])) == {}


def test_share_of_traffic_must_be_explained(tmp_path):
    rows = [(0x100 + i, 8) for i in range(6)]
    write(tmp_path, "klein", rows)
    busy = rows + [(0x400 + i, 8) for i in range(60)]
    assert DbcCatalog([tmp_path]).best(seen(busy)) == {}


def test_close_race_is_marked_uncertain(tmp_path):
    rows = [(0x100 + i, 8) for i in range(10)]
    write(tmp_path, "een", rows)
    write(tmp_path, "twee", rows)
    m = DbcCatalog([tmp_path]).best(seen(rows))[0]
    assert not m.certain and m.runner_up is not None


def test_each_bus_gets_its_own(tmp_path):
    a = [(0x100 + i, 8) for i in range(8)]
    b = [(0x200 + i, 8) for i in range(8)]
    write(tmp_path, "aandrijf", a)
    write(tmp_path, "comfort", b)
    got = DbcCatalog([tmp_path]).best({**seen(a, 0), **seen(b, 1)})
    assert got[0].name == "aandrijf" and got[1].name == "comfort"


def test_unflagged_29bit_id_still_loads_in_cantools(tmp_path):
    (tmp_path / "x.dbc").write_text('VERSION ""\n\nBU_: XXX\n\nBO_ 506855454 CAM: 8 XXX\n SG_ A : 0|8@1+ (1,0) [0|255] "" XXX\n', encoding="utf-8")
    cat = DbcCatalog([tmp_path])
    db = cat.load(tmp_path / "x.dbc")
    assert db is not None and db.messages[0].is_extended_frame and db.messages[0].frame_id == 506855454


def test_broken_file_does_not_stop_anything(tmp_path):
    (tmp_path / "kapot.dbc").write_text("BO_ 256 A: 8 X\nSG_ dit klopt niet", encoding="utf-8")
    cat = DbcCatalog([tmp_path])
    assert cat.load(tmp_path / "kapot.dbc") is None
    assert cat.load(tmp_path / "bestaat_niet.dbc") is None


def test_missing_folder_is_fine(tmp_path):
    assert DbcCatalog([tmp_path / "nergens"]).entries() == []


def test_default_catalog_has_giorgio_and_not_the_obd_answers():
    names = {e.name for e in DbcCatalog(default_dirs()).entries()}
    assert "fca_giorgio" in names and "obd2_responses" not in names


def test_estimated_scales_are_read_from_comments():
    cat = DbcCatalog()
    giorgio = next(e for e in cat.entries() if e.name == "fca_giorgio")
    assert (284, "VEHICLE_SPEED") in cat.estimates(giorgio.path)
