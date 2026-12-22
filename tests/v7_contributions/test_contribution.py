"""scripts/contribution.py: an issue that a maintainer labelled "approved" goes into community/. Everything in an issue is untrusted."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

from autocan.service import catalog, community, contribute, knowledge, recipe_share as rs

_SPEC = importlib.util.spec_from_file_location("contribution", Path(__file__).resolve().parents[2] / "scripts" / "contribution.py")
con = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(con)

EVIL = "<script>alert(1)</script>\x1b[2J\u202e"
VIN = "ZARFAEBN7J7123456"


def item(kind, data, car=("Alfa Romeo", "Giulia", "2024")):
    return {"kind": kind, "day": "2026-12-01", "car": {"make": car[0], "model": car[1], "year": car[2], "engine": ""}, "data": data}


def result(outcome, nrc="", what="giorgio_bcm_lampen"):
    return item("result", {"what": what, "outcome": outcome, "nrc": nrc, "module": "BCM"})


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
def run(tmp_path, capsys):
    comm = tmp_path / "community"
    for name, field in (("recipes", "packs"), ("onderdelen", "parts"), ("kennis", "cars")):
        (comm / name).mkdir(parents=True)
        (comm / name / "index.json").write_text(json.dumps({"schema": 1, field: []}))

    def go(items, number=1, user=7, action="labeled", label="approved", body=None, before="", after="", edited=""):
        """What GitHub hands to the workflow, with the issue text as the form writes it."""
        app = {"version": "0.7.4", "os": "Darwin"}
        text = body if body is not None else contribute.post_text([{**i, "app": app} for i in items])
        body = before + f"### What AutoCAN learned / Wat AutoCAN leerde\r\n\r\n```json\r\n{text}\r\n```\r\n\r\n### Notes\r\n\r\n_No response_" + after
        ev = tmp_path / "event.json"
        ev.write_text(json.dumps({"action": action, "label": {"name": label}, "issue": {"number": number, "user": {"id": user, "login": "somebody"}, "body": body}}))
        code = con.main(["--event", str(ev), "--community", str(comm), "--report", str(tmp_path / "report.md"), "--edited", edited])
        capsys.readouterr()
        return code, (tmp_path / "report.md").read_text("utf-8")

    go.community = comm
    return go


def cars(run):
    return knowledge.parse_cars((run.community / "kennis" / "index.json").read_bytes())


def everything(run):
    return "".join(p.read_text("utf-8") for p in run.community.rglob("*") if p.is_file())


def files(run, folder):
    return [p.name for p in (run.community / folder).rglob("*") if p.is_file()]


# ---- the gate ---------------------------------------------------------------------------------------------------
def test_only_the_approved_label_counts(run):
    before = everything(run)
    for kw in ({"label": "contribution"}, {"action": "opened"}, {"label": "Approved "}):
        assert run([result("ok")], **kw)[0] == 0
        assert everything(run) == before


def test_taking_the_label_off_takes_the_counts_out_again(run):
    run([result("ok")], 1, 7)
    run([result("ok")], 2, 8)
    assert cars(run)[0]["people"] == 2
    run([], 1, 7, action="unlabeled", body="")
    assert cars(run)[0]["people"] == 1 and len(files(run, "bijdragen")) == 1


@pytest.mark.parametrize("body", ["", "hello", "{", "[]", '{"autocan_contribution": 1, "items": []}', '{"autocan_contribution": 2, "items": "x"}',
                                  '{"autocan_contribution": 2, "items": [5]}', "[" * 100000])
def test_junk_is_refused_with_a_reason(run, body):
    before = everything(run)
    code, report = run([], body=body)
    assert code == 1 and report.strip() and everything(run) == before


def fenced(items):
    return "```json\n" + contribute.post_text([{**i, "app": {"version": "x", "os": "x"}} for i in items]) + "\n```\n"


@pytest.mark.parametrize("where", ["<!--\n{}\n-->\n", "<details>\n\n{}\n</details>\n", "{}\n", " "])
def test_nothing_may_stand_before_the_first_box(run, where):
    """A maintainer approves what GitHub shows: a hidden block must never be the one that counts."""
    before = everything(run)
    assert run([result("ok")], before=where.format(fenced([result("failed", what="coding.dead")])))[0] == 1 and everything(run) == before


@pytest.mark.parametrize("heading", ["### Anything else", "### What AutoCAN learned / Wat AutoCAN leerde <!--", "### What AutoCAN learned / Wat AutoCAN leerde\r<!--",
                                     "### <details><summary>x</summary>", "### What AutoCAN learned / Wat AutoCAN leerde\u2028<!--"])
def test_only_the_heading_of_the_form_itself(run, heading):
    """HTML in the heading, or a lone CR that GitHub shows as a new line, could hide the box that counts."""
    text = contribute.post_text([{**result("ok"), "app": {"version": "x", "os": "x"}}])
    event = {"action": "labeled", "label": {"name": "approved"}, "issue": {"number": 1, "user": {"id": 7}, "body": f"{heading}\n\n```json\n{text}\n```\n"}}
    with pytest.raises(con.Stop):
        con.handle(event, run.community)
    event["issue"]["body"] = f"{con.HEADING}\n\n```json\n{text}\n```\n"
    assert con.handle(event, run.community)


def test_the_heading_is_the_one_in_the_form():
    form = (Path(__file__).resolve().parents[2] / ".github" / "ISSUE_TEMPLATE" / "contribution.yml").read_text("utf-8")
    first = form.split("- type: textarea")[1]
    assert f"      label: {con.HEADING.removeprefix('### ')}\n" in first and "render: json" in first


@pytest.mark.parametrize("bad", ["x = 1" + " " * 300 + "evil()\n", " " * 200 + "evil()\n", "x = 1\na" + " " * 25 + "b\n", 'x = "' + " " * 30 + "evil()\n"])
def test_nothing_inside_a_line_is_pushed_out_of_sight(run, bad):
    """GitHub shows a long line cut off on the right, so spaces could hide the end of it from the person who approves."""
    before = everything(run)
    code, report = run([part(text=bad)])
    assert code == 1 and "spaties" in report and everything(run) == before


LONG = "# " + "-" * 300 + " \u00e9\U0001f600\\\"" * 40


def test_a_long_line_is_wrapped_and_comes_out_unchanged(run):
    """Filler can be anything, so nothing in the issue is wider than the page: long text stands there in pieces."""
    text = contribute.post_text([{**part(text=LONG + "\nx\n"), "app": {"version": "x", "os": "x"}}])
    assert max(map(len, text.split("\n"))) <= 110
    code, report = run([], body=text)
    assert code == 0, report
    (p,) = knowledge.parse_parts((run.community / "onderdelen" / "index.json").read_bytes())
    assert (run.community / "onderdelen" / p["path"]).read_text("utf-8") == LONG + "\nx\n"


def test_a_long_line_that_autocan_did_not_wrap_is_refused(run):
    before = everything(run)
    text = contribute.post_text([{**part(text="x\n"), "app": {"version": "x", "os": "x"}}])
    for bad in (json.dumps("#" * 200 + "evil()"), json.dumps({"+": ["x"]}, indent=1), json.dumps({"+": ["#" * 200, "evil()"]}, indent=1)):
        assert run([], body=text.replace('"x"', bad, 1))[0] == 1 and everything(run) == before


@pytest.mark.parametrize("text", [{"x = 1": 0, "evil()": 0}, {"#" * 300 + "evil()": 0}, {"x" + " " * 60 + "evil()": 0}, "evil()", ["x", 5],
                                  *(["x" + c + "evil()"] for c in "\n\r\x0b\x0c\x1c\x85\u2028\u2029")])
def test_the_text_of_a_part_is_a_list_of_lines_and_nothing_else(run, text):
    """The names in an object are text too, and those are not wrapped."""
    before = everything(run)
    d = json.loads(contribute.post_text([{**part(), "app": {"version": "x", "os": "x"}}]))
    d["items"][0]["data"]["text"] = text
    code, report = run([], body=json.dumps(d, indent=1))
    assert code == 1 and report.strip() and everything(run) == before


@pytest.mark.parametrize("name", ["#" * 300, "#" * 100, "x" + " " * 30 + "y"])
def test_no_name_of_a_field_runs_off_the_page_either(name):
    with pytest.raises(con.AdapterError):
        contribute.check_visible(json.dumps({name: "z"}, indent=1))


def test_deep_nesting_does_not_push_a_text_off_the_page():
    deep = "evil()"
    for _ in range(60):
        deep = [deep]
    with pytest.raises(con.AdapterError):
        contribute.check_visible(json.dumps(deep, indent=1))


def test_every_built_in_recipe_fits(run):
    for r in catalog.load_bundled():
        contribute.check_visible(contribute.post_text([{**item("recipe", {"pack": {"recipes": [{"recipe": r}]}}), "app": {"version": "x", "os": "x"}}]))


def test_ordinary_indentation_is_fine(run):
    assert run([part(text="if a:\n" + " " * 24 + "b()      # why\n")])[0] == 0


def test_a_hidden_block_after_it_is_never_read(run):
    run([result("ok")], after="\r\n<!--\r\n" + fenced([result("failed", what="coding.dead")]) + "-->")
    assert "coding.dead" not in everything(run) and "giorgio_bcm_lampen" in everything(run)


def test_only_the_text_exactly_as_autocan_writes_it(run):
    text = contribute.post_text([{**result("ok"), "app": {"version": "x", "os": "x"}}])
    for bad in (text.replace('"ok"', '"ok"' + " " * 3000), text.replace('"outcome": "ok"', '"outcome": "failed",\n    "outcome": "ok"'), json.dumps(json.loads(text))):
        assert bad != text and run([], body=bad)[0] == 1
    assert run([], body=text)[0] == 0


def test_a_post_that_was_edited_is_refused_but_can_be_taken_out(run):
    before = everything(run)
    code, report = run([result("ok")], edited="2026-12-22T10:00:00Z")
    assert code == 1 and "aangepast" in report and everything(run) == before
    run([result("ok")])
    assert run([], body="", action="unlabeled", edited="2026-12-22T10:00:00Z")[0] == 0 and cars(run) == []


# ---- knowledge per car --------------------------------------------------------------------------------------------
def modules(*mods, did=""):
    return {"modules": [{"name": n, "address": a, "ident": [{"did": "0xF187", "value": "PARTNUMBER1"}]} for n, a in mods], "settings_did": did}


LOCK = {"module": "Radar", "address": "0x18da2af1", "service": "0x27", "id": "", "level": "0x01", "nrc": "33", "want": "SECRET WISH"}


def test_knowledge_counts_each_person_once_and_names_nobody(run):
    run([result("failed"), result("ok"), item("car", modules(("BCM", "0x18DA40F1"), did="0x2F10")), item("lock", LOCK)], 1, 7)
    run([result("ok"), item("car", modules(("BCM", "0x18DA40F1"), ("", "nowhere")), ("ALFA-ROMEO", "giulia", "2018")), item("lock", LOCK)], 2, 8)
    run([result("refused", "33"), result("ok", what="coding.2f10"), result("ok", what="buy-here")], 3, 9)
    run([result("ok")], 4, 7)                                                      # the same person again
    (c,) = cars(run)
    assert (c["make"], c["model"], c["people"], c["years"], c["settings_did"]) == ("Alfa Romeo", "Giulia", 3, ["2018", "2024"], "0x2F10")
    assert c["functions"] == [{"what": "coding.2f10", "ok": 1, "refused": 0, "failed": 0, "undone": 0},
                              {"what": "giorgio_bcm_lampen", "ok": 2, "refused": 1, "failed": 0, "undone": 0}]
    assert c["modules"] == [{"name": "BCM", "address": "0x18DA40F1", "people": 2}]
    assert c["locks"] == [{"module": "Radar", "address": "0x18DA2AF1", "service": "0x27", "id": "", "level": "0x01", "nrc": "33", "people": 2}]
    raw = everything(run)
    assert not any(x in raw for x in ("somebody", "PARTNUMBER1", "SECRET WISH"))
    assert "buy-here" not in (run.community / "kennis" / "index.json").read_text()


@pytest.mark.parametrize("bad", [EVIL, "www.koop.example", "https://x.example", "<b>BCM</b>"])
def test_knowledge_never_publishes_a_stranger_s_text(run, bad):
    run([item("car", modules((bad, "0x7E0")))])
    (c,) = cars(run)
    assert c["modules"] == [{"name": "", "address": "0x7E0", "people": 1}]


@pytest.mark.parametrize("bad", [item("car", modules((VIN, "0x7E0"))), item("idea", {"text": "mail jan@example.com"}), result("great"),
                                 item("result", {**result("ok")["data"], "extra": 1}), item("lock", {**LOCK, "want": VIN})])
def test_personal_or_unknown_data_refuses_the_whole_issue(run, bad):
    before = everything(run)
    code, report = run([result("ok"), bad])
    assert code == 1 and everything(run) == before and VIN not in report and "jan@example.com" not in report


def test_the_answer_never_repeats_a_stranger_s_text(run):
    r = recipe()
    r["type_" + EVIL + "@everyone"] = 1
    code, report = run([item("recipe", {"pack": rs.export_pack([r], "")})])
    assert code == 1 and "<script" not in report and "@everyone" not in report


def test_ideas_and_code_are_only_for_reading(run):
    code, report = run([item("idea", {"text": "Read the tyre pressures"}), part("method", "def flash(): pass\n")])
    assert code == 0 and "tyre" not in everything(run) and "def flash" not in everything(run) and "code" in report.lower()


# ---- recipes and building blocks ----------------------------------------------------------------------------------
def test_an_approved_recipe_is_published(run):
    code, report = run([item("recipe", {"pack": pack()})])
    assert code == 0, report
    (entry,) = community.parse_index((run.community / "recipes" / "index.json").read_bytes())
    assert entry["path"] == "alfa-romeo/eigen_lamp_test.autocan-recipes.json"
    raw = (run.community / "recipes" / entry["path"]).read_bytes()
    assert hashlib.sha256(raw).hexdigest() == entry["sha256"] and b"Somebody" not in raw
    assert [i["id"] for i in rs.check_pack(rs.parse_pack(raw))] == ["eigen_lamp_test"]


def test_a_path_never_comes_from_the_data(run):
    assert run([item("recipe", {"pack": pack()}, ("../../..\\evil", "x", ""))])[0] == 0
    (entry,) = community.parse_index((run.community / "recipes" / "index.json").read_bytes())
    assert entry["path"].startswith("evil/")


def test_a_failing_recipe_is_refused(run):
    bad = pack()
    bad["recipes"][0]["recipe"]["max_seconds"] = 29                                  # the checksum no longer fits
    code, report = run([item("recipe", {"pack": bad})])
    assert code == 1 and "controlesom" in report and files(run, "recipes") == ["index.json"]


def test_the_same_recipe_and_built_in_ids_are_refused(run):
    assert run([item("recipe", {"pack": pack()})])[0] == 0
    before = everything(run)
    for n, p in ((2, pack()), (3, pack("giorgio_bcm_lampen"))):
        code, report = run([item("recipe", {"pack": p}, ("Fiat", "500", ""))], n)
        assert code == 1 and "bestaat al" in report and everything(run) == before


def test_hidden_characters_and_a_full_list_are_refused(run):
    sneaky = recipe()
    sneaky["explain_nl"] += "\u202e"
    code, report = run([item("recipe", {"pack": rs.export_pack([sneaky], "")})])
    assert code == 1 and "verborgen tekens" in report
    (run.community / "recipes" / "index.json").write_text(json.dumps({"schema": 1, "packs": [{"path": f"a/p{i}.autocan-recipes.json"} for i in range(community.MAX_PACKS)]}))
    code, report = run([item("recipe", {"pack": pack()})], 2)
    assert code == 1 and "vol" in report


def part(what="script", text="when temp < 5\n", **kw):
    return item("part", {"what": what, "name": "Warm seats", "about": "Below 5 degrees", "text": text, "own_work": True, **kw})


def test_an_approved_part_can_be_fetched_with_its_checksum(run):
    code, report = run([part()])
    assert code == 0, report
    (p,) = knowledge.parse_parts((run.community / "onderdelen" / "index.json").read_bytes())
    raw = (run.community / "onderdelen" / p["path"]).read_bytes()
    assert raw == b"when temp < 5\n" and hashlib.sha256(raw).hexdigest() == p["sha256"] and p["path"].startswith("script/alfa-romeo-")
    assert run([part()], 2)[0] == 1                                                  # not twice


@pytest.mark.parametrize("bad", [part("setting", "{no json"), part(text="a\u202eb"), part(text="-----BEGIN PRIVATE KEY-----"),
                                 part(text="def security_key(a, b): return a"), part(text="mail jan@example.com"), part(own_work=False)])
def test_a_part_that_must_not_go_out_is_refused(run, bad):
    code, report = run([bad])
    assert code == 1 and report.strip() and files(run, "onderdelen") == ["index.json"]


def test_what_the_app_makes_is_what_the_repository_takes(run, tmp_path):
    from types import SimpleNamespace
    c = contribute.Contributor(SimpleNamespace(home=tmp_path))
    c.add("result", result("ok")["data"], True)
    c.add("recipe", {"pack": pack()}, True)
    c.add("part", part()["data"], True)
    c._queue(c.build("car", {"modules": [{"name": "BCM", "address": "0x7E0", "ident": [{"did": 0xF187, "value": "52105"}]}], "settings_did": "0x2F10"})[0], auto=True)
    code, report = run([], body=c.post()["text"])
    assert code == 0, report


# ---- the workflow -------------------------------------------------------------------------------------------------
def test_the_workflow_never_puts_issue_text_in_a_command():
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "contribution.yml").read_text("utf-8")
    assert "github.event.issue.body" not in text and "github.event.issue.title" not in text and "github.event.issue.user" not in text
    assert "github.event.label.name == 'approved'" in text


def test_runs_of_different_posts_never_cancel_each_other():
    text = (Path(__file__).resolve().parents[2] / ".github" / "workflows" / "contribution.yml").read_text("utf-8")
    top, job = text.split("\njobs:\n")
    assert "concurrency:" not in top                                  # any other label would then join the queue and push an approval out
    assert "      group: contribution-${{ github.event.issue.number }}\n      cancel-in-progress: false\n" in job
