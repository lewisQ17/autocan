"""A third language is a folder: found by itself, falls back per text to English and then Dutch, and keeps its own rules."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from autocan import i18n
from autocan.scripttools import cli

HERE = Path(__file__).parent


@pytest.fixture
def polish(tmp_path, monkeypatch):
    """A small language folder next to a small English one."""
    def put(rel, d):
        p = tmp_path / "i18n" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(d, ensure_ascii=False), "utf-8")

    put("glossary.json", {"Foutcodes": "Fault codes"})
    put("en/index.json", {"areas": ["a"]})
    put("en/a.json", {"Noodstop": "Emergency stop", "{n} proef": ["{n} test", "{n} tests"], "{n} bestand": ["{n} file", "{n} files"], "Dag {naam}": "Hello {naam}", "Welkom terug {naam}": "Welcome back {naam}"})
    put("en/data/x.json", {"1": {"text": "English"}, "2": {"text": "Only English"}})
    put("pl/index.json", {"areas": ["a", "weg"], "name": "Polski", "locale": "pl-PL", "machine": True})
    put("pl/a.json", {"Noodstop": "Stop", "{n} proef": {"one": "{n} próba", "few": "{n} próby", "many": "{n} prób", "other": "{n} próby"}, "Dag {naam}": "Hej {imie}", "Welkom terug {naam}": "Witaj {naam}"})
    put("pl/data/x.json", {"1": {"text": "Polski"}})
    put("Raar map/index.json", {"areas": ["a"]})
    monkeypatch.setattr(i18n, "CATALOG_DIR", tmp_path / "i18n/en")
    for store in ("_catalogs", "_own", "_data", "_tpl"):
        monkeypatch.setattr(i18n, store, {})
    i18n.languages.cache_clear()
    yield tmp_path / "i18n"
    i18n.languages.cache_clear()


def in_lang(code, fn):
    tok = i18n.set_lang(code)
    try:
        return fn()
    finally:
        i18n.reset_lang(tok)


def test_server_finds_the_folder_and_falls_back(polish):
    assert list(i18n.languages()) == ["nl", "en", "pl"]
    assert [i18n.norm_lang(x) for x in ("pl", "PL-pl", "fr", "en-GB", None, "x" * 50)] == ["pl", "pl", "nl", "en", "nl", "nl"]
    got = in_lang("pl", lambda: [i18n.t("Noodstop"), i18n.t("Foutcodes"), i18n.t("Staat nergens"), i18n.tn("{n} bestand", "{n} bestanden", 1)])
    assert got == ["Stop", "Fault codes", "Staat nergens", "1 file"]
    assert in_lang("pl", lambda: [i18n.tn("{n} proef", "{n} proeven", n) for n in (1, 2, 5, 22)]) == ["1 próba", "2 próby", "5 prób", "22 próby"]
    assert in_lang("pl", lambda: [i18n.data_text("x", k, "text", "NL") for k in (1, 2, 3)]) == ["Polski", "Only English", "NL"]
    assert in_lang("pl", lambda: i18n.pick({"a_nl": "n", "a_en": "e", "a_pl": "p"}, "a")) == "p"
    assert in_lang("pl", lambda: i18n.tr_html('<html lang="nl"><p>Noodstop</p>')) == '<html lang="pl"><p>Stop</p>'
    assert in_lang("en", lambda: [i18n.t("Noodstop"), i18n.tn("{n} proef", "{n} proeven", 2)]) == ["Emergency stop", "2 tests"]
    assert i18n.t("Noodstop") == "Noodstop"


def test_coverage_names_what_is_left(polish, capsys):
    c = i18n.coverage("pl")
    assert (c["total"], c["done"], c["percent"]) == (6, 4, 66) and set(c["missing"]) == {"Foutcodes", "{n} bestand"} and c["wrong"] == ["Dag {naam}"]
    assert cli.main(["talen", "pl"]) == 1
    assert "klopt niet\t'Dag {naam}'" in capsys.readouterr().out
    assert cli.main(["talen", "--json"]) == 0 and json.loads(capsys.readouterr().out)["pl"]["machine"] is True


@pytest.mark.skipif(not shutil.which("node"), reason="node ontbreekt")
def test_browser_finds_the_folder_and_falls_back(polish):
    res = subprocess.run(["node", str(HERE / "languages.mjs"), str(polish)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    out = json.loads(res.stdout)
    pl, en, nl = out["pl"], out["en"], out["nl"]
    assert [pl[k] for k in ("lang", "own", "english", "dutch", "english_plural", "sep", "tag")] == ["pl", "Stop", "Fault codes", "Staat nergens", "1 file", ",", "pl-PL"]
    assert pl["plural"] == ["1 próba", "2 próby", "5 prób", "22 próby"]
    assert pl["data"]["title_nl"] == "Stop" and pl["data"]["text_nl"] == "Witaj Jan" and pl["data"]["a_nl"] == "Something"
    assert [en[k] for k in ("own", "sep", "tag")] == ["Emergency stop", ".", "en-GB"] and en["data"]["title_nl"] == "Hand made"
    assert [nl[k] for k in ("own", "sep", "tag")] == ["Noodstop", ",", "nl-BE"] and nl["data"]["title_nl"] == "Noodstop"
    assert out["list"][0] == ["nl", "en", "pl"] and out["list"][2]["machine"] is True
    for lang, want in out["rules"].items():                      # the server must pick the same form as the browser
        rule = i18n._PLURAL.get(lang, lambda n: "one" if n == 1 else "other")
        assert [rule(n) for n in range(200)] == want, lang


@pytest.mark.parametrize("code", [c for c in i18n.languages() if c not in ("nl", "en")] or [None])
def test_every_language_in_the_program_is_well_formed(code):
    if code:
        assert i18n.coverage(code)["wrong"] == []


async def test_the_list_for_the_language_choice(app):
    rows = (await app("GET", "languages"))["languages"]
    assert [(x["code"], x["coverage"]) for x in rows][:2] == [("nl", 100), ("en", 100)] and rows[0]["machine"] is False
