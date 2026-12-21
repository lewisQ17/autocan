"""i18n: catalog checker, JS unit test, and the Python header -> language path (docs/I18N.md)."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from autocan import i18n

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(Path(__file__).parent))
import check_catalogs  # noqa: E402


def test_catalogs_complete():
    assert check_catalogs.check() == []


def test_glossary_size_and_key_terms():
    g = json.loads((ROOT / "autocan/web/i18n/glossary.json").read_text("utf-8"))
    assert len(g) >= 80
    for k, v in {"Noodstop": "Emergency stop", "Meekijken en leren": "Watch and learn", "Foutcodes": "Fault codes",
                 "Rijkritisch": "Safety-critical", "Eenvoudig": "Simple", "Schrijfrecht testen": "Test write access"}.items():
        assert g[k] == v


def test_catalog_index_lists_existing_files():
    d = ROOT / "autocan/web/i18n/en"
    for a in json.loads((d / "index.json").read_text("utf-8"))["areas"]:
        assert isinstance(json.loads((d / f"{a}.json").read_text("utf-8")), dict)


def test_js_unit():
    node = shutil.which("node") or next(iter(sorted(Path.home().glob(".nvm/versions/node/*/bin/node"))), None)
    if not node:
        pytest.skip("node niet gevonden")
    r = subprocess.run([str(node), str(ROOT / "tests/i18n/test_i18n.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_python_t_and_fallback():
    assert i18n.get_lang() == "nl"
    assert i18n.t("Niet gevonden.") == "Niet gevonden."
    tok = i18n.set_lang("en-GB")
    try:
        assert i18n.t("Niet gevonden.") == "Not found."
        assert i18n.t("Onbekende zin {x}", x=4) == "Onbekende zin 4"
        assert i18n.pick({"explain_nl": "Dutch", "explain_en": "English"}, "explain") == "English"
        assert i18n.pick({"explain_nl": "Dutch"}, "explain") == "Dutch"
        assert i18n.tn("{n} proefstuk", "{n} proefstukken", 2) == "2 proefstukken"
    finally:
        i18n.reset_lang(tok)
    assert i18n.get_lang() == "nl"


@pytest.mark.parametrize("header,expected", [("en", "en"), ("EN-us", "en"), ("nl", "nl"), ("fr", "nl"), ("", "nl"), (None, "nl")])
def test_header_to_language(header, expected):
    assert i18n.lang_from_header(header) == expected


async def test_middleware_sets_language_per_request():
    async def h(_r):
        return web.json_response({"lang": i18n.get_lang(), "msg": i18n.t("Niet gevonden.")})
    app = web.Application(middlewares=[i18n.lang_mw])
    app.router.add_get("/x", h)
    async with TestClient(TestServer(app)) as c:
        en = await (await c.get("/x", headers={i18n.LANG_HEADER: "en"})).json()
        nl = await (await c.get("/x")).json()
        again = await (await c.get("/x", headers={i18n.LANG_HEADER: "en"})).json()
    assert en == {"lang": "en", "msg": "Not found."} == again
    assert nl == {"lang": "nl", "msg": "Niet gevonden."}


def test_server_text_in_the_browser_and_in_documents():
    r = subprocess.run(["node", str(Path(__file__).parent / "test_i18n_server.mjs")], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_html_report_is_translated_but_markup_is_not():
    tok = i18n.set_lang("en")
    try:
        out = i18n.tr_html("<p class='Klaar'>Katalysator</p>")
    finally:
        i18n.reset_lang(tok)
    assert out == "<p class='Klaar'>Catalytic converter</p>"
