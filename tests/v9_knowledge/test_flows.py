"""w1 and w2: search by complaint, guided fault finding (own simulator, no real car)."""
import json
import time

import pytest

from autocan.kb import symptoms
from autocan.service.report import WorkshopReport
from autocan.v9.knowledge import flows


def test_every_flow_file_is_sound():
    files = list(flows.DIR.glob("*.json"))
    assert len(files) >= 15 and len(flows.load()) == len(files)
    for p in files:
        f = json.loads(p.read_text(encoding="utf-8"))
        assert flows.problems(f) == [], p.name
        assert set(f["concepts"]) <= set(symptoms.NL), p.name
        assert p.stem == f["id"] and (f["concepts"] or f["codes"])


def test_a_broken_flow_is_refused():
    bad = {"id": "x", "title_nl": "x", "intro_nl": "x", "steps": {"a": {"ask": "?", "yes": "weg", "no": "b"}, "b": {"end": "goed", "text": "x", "next": []}, "los": {"end": "raar", "text": "x", "next": []}}}
    assert any("weg bestaat niet" in p for p in flows.problems(bad)) and any("onbereikbaar" in p for p in flows.problems(bad))


@pytest.mark.parametrize("q, code", [("trilt stationair", "P0300"), ("start niet", "P0335"), ("verbruikt te veel", "P0172")])
def test_complaint_finds_codes(q, code):
    r = symptoms.search(q, [], 400)
    assert r["concepts"] and code in [i["code"] for i in r["items"]]


def test_a_code_of_this_car_comes_first_and_is_marked():
    r = symptoms.search("trilt stationair", ["P0304"], 20)
    assert r["items"][0]["code"] == "P0304" and r["items"][0]["present"] is True


def test_nonsense_finds_nothing():
    r = symptoms.search("qzxw", [], 20)
    assert r["concepts"] == [] and r["items"] == []


async def test_symptom_route_gives_flows(app):
    r = await app.call("GET", "/symptom?q=motor%20trilt")
    assert r["items"] and any(f["id"] == "misfire" for f in r["flows"])


async def test_one_code_gives_its_search_and_what_you_notice(app):
    r = await app.call("GET", "/flows?codes=P0301")
    assert r["items"][0]["id"] == "misfire" and r["items"][0]["for_codes"] == ["P0301"]
    assert any(s["label_nl"] for s in r["notice"])


async def _walk(app, flow, answers):
    v, seen = await app.call("POST", "/flow", {"flow": flow}), set()
    for _ in range(40):
        if v["kind"] == "end":
            return v
        again = v["text_nl"] in seen                  # a step that asks to try once more: the second time "I cannot measure this"
        seen.add(v["text_nl"])
        body = ({"answer": "skip"} if again else {}) if v["kind"] == "measure" else {"answer": answers.get(v["text_nl"], "no")}
        if v["kind"] == "ask" and body["answer"] not in [o["id"] for o in v["options"]]:
            body["answer"] = v["options"][0]["id"]
        v = await app.call("POST", f"/flow/{v['run']}", body)
    raise AssertionError("geen einde")


async def test_runner_reads_the_car_and_keeps_the_result(app, monkeypatch):
    monkeypatch.setattr(flows, "MAX_SECONDS", 0.3)
    await app.connect()
    t0 = time.time()
    v = await _walk(app, "laden", {})
    measured = [x for s in v["trail"] for x in s["values"]]
    assert measured and any("V" in x["text"] for x in measured)          # really read from the simulator
    res = (await app.call("GET", "/results"))["items"]
    assert res[0]["flow"] == "laden" and res[0]["end"] == v["end"]
    assert app.s.faultfinding.results(t0)[0]["text_nl"] == v["text_nl"]


async def test_every_flow_ends_on_the_simulator(app, monkeypatch):
    monkeypatch.setattr(flows, "MAX_SECONDS", 0.05)
    await app.connect()
    for f in flows.load():
        assert (await _walk(app, f, {}))["end"] in flows.ENDS


async def test_measuring_needs_a_car_back_works_and_only_a_person_starts(app):
    await app.call("POST", "/flow", {"flow": "misfire"}, human=False, status=403)
    await app.call("POST", "/flow", {"flow": "bestaat-niet"}, status=404)
    v = await app.call("POST", "/flow", {"flow": "misfire"})
    first = v["text_nl"]
    v = await app.call("POST", f"/flow/{v['run']}", {"answer": "no"})
    v = await app.call("POST", f"/flow/{v['run']}", {"back": True})
    assert v["text_nl"] == first and v["trail"] == []
    await app.call("POST", f"/flow/{v['run']}", {"answer": "misschien"}, status=400)


async def test_findings_reach_the_workshop_report(app, monkeypatch):
    monkeypatch.setattr(flows, "MAX_SECONDS", 0.05)
    await app.connect()
    store = WorkshopReport(app.s)
    car = app.s.extras.garage.create({"name": "Proef", "make": "Opel", "model": "Astra", "year": 2014})
    await app.call("PUT", f"/car/{car['id']}/notes", {"oil": "5W-30 <b>"})
    await app.call("PUT", "/adas", {"done": ["camera-before0"]})
    r = await store.start("Proef")
    await _walk(app, "laden", {})
    done = await store.finish(r["id"])
    assert done["findings"][0]["flow"] == "laden" and done["car_values"][0]["value"] == "5W-30 <b>" and done["adas"][0]["done"]
    html = store.to_html(r["id"])
    assert "Stap voor stap uitgezocht" in html and "5W-30 &lt;b&gt;" in html and "Rijhulp nagekeken" in html
