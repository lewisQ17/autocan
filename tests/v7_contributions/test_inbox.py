"""scripts/inzendingen.py, the maintainer's local inbox, against a small fake /v1/export. Everything it reads is untrusted."""
from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from autocan.service import catalog, community, recipe_share as rs

_SPEC = importlib.util.spec_from_file_location("inzendingen", Path(__file__).resolve().parents[2] / "scripts" / "inzendingen.py")
inz = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(inz)

TOKEN = "export-token-for-tests-only"
EVIL = "<script>alert(1)</script>\x1b[2J\u202e"


def iid(n):
    return f"{n:032x}"


def item(seq, kind, data, who="aaaaaaaaaaaa", car=("Alfa Romeo", "Giulia", "2024"), received="2026-12-01T10:00:00.000Z"):
    return {"seq": seq, "received": received, "contributor": who, "id": iid(seq), "kind": kind, "day": "2026-12-01",
            "app": {"version": "0.7.2", "os": "Darwin"}, "car": {"make": car[0], "model": car[1], "year": car[2], "engine": ""},
            "data": data}


def result(seq, outcome, who, nrc="", what="giorgio_bcm_lampen"):
    return item(seq, "result", {"what": what, "outcome": outcome, "nrc": nrc, "module": "BCM"}, who)


def recipe(rid="eigen_lamp_test"):
    r = next(json.loads(json.dumps(i)) for i in catalog.load_bundled() if i["id"] == "giorgio_bcm_lampen")
    for k in [k for k in r if k.startswith("_")] + ["source", "group", "confidence_nl"]:
        r.pop(k, None)
    for s in r["steps"]:
        for k in [k for k in s if k.startswith("_")]:
            s.pop(k)
        if s["type"] == "io":
            s["did"] = "0x0912"
            if s["control"] == "short_term_adjust":
                s["state"] = "01"
    r.update(id=rid, confidence="eigen", sources=["eigen:meekijkkabel"], status="klaar")
    return r


def pack(rid="eigen_lamp_test", author="Somebody"):
    return rs.export_pack([recipe(rid)], author)


@pytest.fixture
def server():
    state = {"items": [], "auth": [], "page": 2, "redirect": None}

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            state["auth"].append(self.headers.get("Authorization"))
            if state["redirect"]:
                self.send_response(302)
                self.send_header("Location", state["redirect"])
                self.end_headers()
                return
            u = urlsplit(self.path)
            if u.path != "/v1/export" or self.headers.get("Authorization") != f"Bearer {TOKEN}":
                self.send_response(401)
                self.end_headers()
                return
            after = int(parse_qs(u.query)["after"][0])
            rest = [i for i in state["items"] if i["seq"] > after]
            page = rest[:state["page"]]
            body = json.dumps({"items": page, "next": page[-1]["seq"] if len(rest) > len(page) else None}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    state["url"] = f"http://127.0.0.1:{srv.server_address[1]}"
    yield state
    srv.shutdown()


@pytest.fixture
def run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AUTOCAN_EXPORT_TOKEN", TOKEN)
    monkeypatch.delenv("AUTOCAN_EXPORT_TOKEN_CMD", raising=False)
    monkeypatch.delenv("AUTOCAN_CONTRIB_URL", raising=False)
    comm = tmp_path / "community"
    comm.mkdir()
    (comm / "index.json").write_text('{"schema": 1, "packs": []}')

    def go(*args):
        code = inz.main(["--map", str(tmp_path / "inbox"), "--community", str(comm), *args])
        out = capsys.readouterr()
        assert TOKEN not in out.out + out.err
        return code, out.out + out.err

    go.inbox, go.community = tmp_path / "inbox", comm
    return go


def stored(run):
    return [json.loads(x) for x in (run.inbox / "inzendingen.jsonl").read_text("utf-8").splitlines()]


def fetch(run, server, items, *extra):
    server["items"] = items
    code, out = run("ophalen", "--adres", server["url"], *extra)
    assert code == 0, out
    return out


def html_of(run, server, items):
    fetch(run, server, items)
    code, out = run("overzicht")
    assert code == 0, out
    return (run.inbox / "overzicht.html").read_text("utf-8")


# ---- ophalen --------------------------------------------------------------------------------------------------
def test_fetch_is_paged_and_resumable(run, server):
    fetch(run, server, [result(n, "ok", "a" * 12) for n in (1, 2, 3, 4, 5)])
    assert [i["seq"] for i in stored(run)] == [1, 2, 3, 4, 5]
    server["auth"].clear()
    out = fetch(run, server, server["items"] + [result(6, "ok", "a" * 12)])
    assert [i["seq"] for i in stored(run)] == [1, 2, 3, 4, 5, 6] and "1 nieuw" in out
    assert len(server["auth"]) == 1


def test_fetch_again_from_the_start_drops_what_was_deleted(run, server):
    fetch(run, server, [result(n, "ok", "a" * 12) for n in (1, 2, 3)])
    fetch(run, server, [result(2, "ok", "a" * 12)], "--alles")
    assert [i["seq"] for i in stored(run)] == [2]


def test_fetch_drops_local_copies_older_than_24_months(run, server):
    old = item(1, "idea", {"text": "old"}, received="2020-01-01T00:00:00.000Z")
    fetch(run, server, [old, result(2, "ok", "a" * 12)])
    assert [i["seq"] for i in stored(run)] == [2]


def test_token_from_a_command(run, server, monkeypatch):
    monkeypatch.delenv("AUTOCAN_EXPORT_TOKEN")
    monkeypatch.setenv("AUTOCAN_EXPORT_TOKEN_CMD", f'"{sys.executable}" -c "print(\'{TOKEN}\')"'.replace("\\", "/"))
    fetch(run, server, [result(1, "ok", "a" * 12)])
    assert server["auth"] == [f"Bearer {TOKEN}"]


def test_fetch_needs_a_token_https_and_never_follows_a_redirect(run, server, monkeypatch):
    code, out = run("ophalen", "--adres", "http://receiver.example")
    assert code != 0 and "https" in out
    server["redirect"] = server["url"] + "/elsewhere"
    code, out = run("ophalen", "--adres", server["url"])
    assert code != 0 and len(server["auth"]) == 1
    monkeypatch.delenv("AUTOCAN_EXPORT_TOKEN")
    code, out = run("ophalen", "--adres", server["url"])
    assert code != 0 and "AUTOCAN_EXPORT_TOKEN" in out


def test_junk_from_the_server_is_skipped_not_fatal(run, server):
    server["page"] = 10
    good = result(10, "ok", "a" * 12)
    server["items"] = [good, {**result(11, "ok", "a" * 12), "id": "../../x"}]
    code, out = run("ophalen", "--adres", server["url"])
    assert code == 0 and [i["seq"] for i in stored(run)] == [10] and "overgeslagen" in out
    assert not any(inz.valid(j) for j in (None, "x", {"seq": "7", "id": iid(7)}, {"seq": 9}, {**good, "seq": True}))


# ---- overzicht ------------------------------------------------------------------------------------------------
def test_overview_counts_people_not_reports(run, server):
    html = html_of(run, server, [
        result(1, "ok", "a" * 12), result(2, "ok", "a" * 12), result(3, "ok", "b" * 12),
        result(4, "refused", "c" * 12, "33"), result(5, "failed", "d" * 12),
    ])
    assert "Alfa Romeo Giulia 2024" in html
    row = html[html.index("giorgio_bcm_lampen"):].split("</tr>")[0]
    cells = [c.split("</td>")[0] for c in row.split("<td>")[1:]]
    assert cells == ["2", "1 (NRC 33: 1)", "1", "0"]


def test_overview_is_self_contained_and_escapes_everything(run, server):
    car = (EVIL, EVIL, EVIL)
    items = [
        item(1, "result", {"what": EVIL, "outcome": "ok", "nrc": EVIL, "module": EVIL}, EVIL, car),
        item(2, "recipe", {"pack": {"recipes": [{"recipe": {"id": EVIL, "name_nl": EVIL}}]}}, car=car),
        item(3, "car", {"modules": [{"name": EVIL, "address": EVIL, "ident": [{"did": EVIL, "value": EVIL}]}], "settings_did": EVIL}, car=car),
        item(4, "part", {"what": EVIL, "name": EVIL, "about": EVIL, "text": EVIL, "own_work": True}, car=car),
        item(5, "lock", {k: EVIL for k in ("module", "address", "service", "id", "level", "nrc", "want")}, car=car),
        item(6, "idea", {"text": EVIL}, car=car), item(7, "error", {"where": EVIL, "text": EVIL}, car=car),
        item(8, "idea", {"text": "\ud800"}), item(9, "car", {"modules": "no", "settings_did": 5}), item(10, "result", []),
    ]
    server["page"] = 20
    html = html_of(run, server, items)
    assert "<script" not in html and "\x1b" not in html and "\u202e" not in html
    assert "&lt;script&gt;" in html
    assert "src=" not in html and "href=" not in html and "@import" not in html and "url(" not in html
    assert "default-src 'none'" in html and "prefers-color-scheme: dark" in html and "viewport" in html
    assert "<details>" in html and "<details open" not in html


def test_overview_cars_modules_ideas_errors_and_recipes(run, server):
    mod = {"modules": [{"name": "Body computer", "address": "0x40", "ident": [{"did": "0xF187", "value": "50546789"}]}],
           "settings_did": "0x2F10"}
    tb = "Traceback (most recent call last):\n  File \"x.py\", line {n}\nTimeoutError: no answer from 0x{h}"
    server["page"] = 20
    html = html_of(run, server, [
        item(1, "car", mod, "a" * 12), item(2, "car", mod, "b" * 12),
        item(3, "idea", {"text": "Read the tyre pressures"}),
        item(4, "error", {"where": "session", "text": tb.format(n=10, h="7E0")}, "a" * 12),
        item(5, "error", {"where": "session", "text": tb.format(n=99, h="18DA40F1")}, "b" * 12),
        item(6, "recipe", {"pack": pack()}),
        item(7, "recipe", {"pack": {"format": "autocan-recipes", "schema": 1, "recipes": [{"recipe": {"id": "broken_one"}}]}}),
    ])
    assert "0x2F10" in html and "Body computer" in html and "50546789" in html and "Read the tyre pressures" in html
    assert html.count("TimeoutError") >= 1 and "2 meldingen van 2 mensen" in html
    assert "eigen_lamp_test" in html and "door de controle" in html
    assert "broken_one" in html and "Afgekeurd" in html
    assert f"goedkeuren {iid(6)}" in html and f"goedkeuren {iid(7)}" not in html


def test_locked_section_is_a_todo_list_sorted_by_people(run, server):
    def lock(seq, who, module, nrc, want):
        return item(seq, "lock", {"module": module, "address": "0x40", "service": "0x27", "id": "", "level": "0x01",
                                  "nrc": nrc, "want": want}, who)
    server["page"] = 20
    html = html_of(run, server, [
        lock(1, "a" * 12, "Radio", "35", "rare wish"),
        lock(2, "a" * 12, "Bodymodule", "33", "lamps"), lock(3, "b" * 12, "Bodymodule", "33", "horn"),
        lock(4, "c" * 12, "Bodymodule", "33", "lamps"), lock(5, "c" * 12, "Bodymodule", "33", "lamps"),
    ])
    part = html[html.index("Zit nog op slot"):]
    assert part.index("Bodymodule") < part.index("Radio")
    assert "3 mensen" in part and "1 mens<" in part and "horn" in part and "0x27" in part and "33" in part


# ---- bewaar ---------------------------------------------------------------------------------------------------
def test_keep_writes_one_part_under_a_name_that_is_not_from_the_data(run, server):
    text = "echo hi\x1b[31m\r\nsecond\tline\n"
    fetch(run, server, [item(1, "part", {"what": "../../x", "name": "../../.zshrc", "about": "a", "text": text, "own_work": True}),
                        item(2, "idea", {"text": "x"})])
    code, out = run("bewaar", iid(1))
    assert code == 0, out
    (path,) = (run.inbox / "onderdelen").iterdir()
    assert path.suffix == ".txt" and path.name == f"onderdeel-{hashlib.sha256(iid(1).encode()).hexdigest()[:16]}.txt"
    assert path.read_bytes() == b"echo hi[31m\nsecond\tline\n"
    assert not list(run.inbox.rglob(".zshrc"))
    for wrong in (iid(2), iid(99), "../x"):
        code, _ = run("bewaar", wrong)
        assert code != 0


# ---- goedkeuren -----------------------------------------------------------------------------------------------
def approve(run, server, items, n=1):
    fetch(run, server, items)
    return run("goedkeuren", iid(n))


def test_approve_writes_the_pack_and_the_index(run, server):
    code, out = approve(run, server, [item(1, "recipe", {"pack": pack()}, car=("Alfa Romeo", "Giulia", ""))])
    assert code == 0, out
    (entry,) = community.parse_index((run.community / "index.json").read_bytes())
    assert entry["path"] == "alfa-romeo/eigen_lamp_test.autocan-recipes.json"
    raw = (run.community / entry["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
    written = rs.parse_pack(raw)
    assert [i["id"] for i in rs.check_pack(written)] == ["eigen_lamp_test"]
    assert written["author"] == "" and b"Somebody" not in raw


def test_approve_never_takes_a_path_from_the_data(run, server, tmp_path):
    code, out = approve(run, server, [item(1, "recipe", {"pack": pack()}, car=("../../..\\evil", "x", ""))])
    assert code == 0, out
    (entry,) = community.parse_index((run.community / "index.json").read_bytes())
    assert entry["path"].startswith("evil/") and (run.community / entry["path"]).resolve().is_relative_to(run.community)


def test_approve_refuses_a_failing_recipe(run, server):
    bad = pack()
    bad["recipes"][0]["recipe"]["max_seconds"] = 29   # checksum no longer fits
    code, out = approve(run, server, [item(1, "recipe", {"pack": bad})])
    assert code != 0 and "controlesom" in out
    assert [p.name for p in run.community.rglob("*") if p.is_file()] == ["index.json"]


def test_approve_refuses_the_same_recipe_id_and_built_in_ids(run, server):
    items = [item(1, "recipe", {"pack": pack()}), item(2, "recipe", {"pack": pack()}, car=("Fiat", "500", "")),
             item(3, "recipe", {"pack": pack("giorgio_bcm_lampen")})]
    fetch(run, server, items)
    assert run("goedkeuren", iid(1))[0] == 0
    before = (run.community / "index.json").read_bytes()
    for n in (1, 2, 3):
        code, out = run("goedkeuren", iid(n))
        assert code != 0 and "bestaat al" in out, out
    assert (run.community / "index.json").read_bytes() == before


def test_approve_refuses_hidden_characters_and_a_full_index(run, server):
    sneaky = recipe()
    sneaky["explain_nl"] += "\u202e"
    code, out = approve(run, server, [item(1, "recipe", {"pack": rs.export_pack([sneaky], "")})])
    assert code != 0 and "verborgen tekens" in out
    full = {"schema": 1, "packs": [{"path": f"a/p{i}.autocan-recipes.json"} for i in range(community.MAX_PACKS)]}
    (run.community / "index.json").write_text(json.dumps(full))
    code, out = approve(run, server, [item(2, "recipe", {"pack": pack()})], 2)
    assert code != 0 and "vol" in out
