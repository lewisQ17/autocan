"""w0: recalls. The registers are answered by this test, nothing goes online."""
import json
from urllib.parse import parse_qs, urlsplit

import pytest

from autocan.session.errors import BadRequest
from autocan.v9.knowledge import recalls

VIN = "WVWZZZ1KZAW000001"
RDW_ROW = {"referentiecode_rdw": "NLB1234567", "publicatiedatum_rdw": "20200115", "omschrijving_defect": "De airbag kan scheuren.", "materi_le_gevolgen": "Letsel", "beschrijving_van_het_herstel": "Airbag vervangen"}


class Net:
    def __init__(self, fail=()):
        self.urls, self.fail = [], fail

    def __call__(self, url):
        self.urls.append(url)
        host = urlsplit(url).hostname
        if host in self.fail:
            raise OSError("weg")
        if "recallsByVehicle" in url:
            return {"results": [{"NHTSACampaignNumber": "19V001", "ReportReceivedDate": "03/02/2019", "Summary": "Fuel leak", "Consequence": "Fire", "Remedy": "Replace"}]}
        if "mu2x" in url:
            return [{"type": "GOLF", "referentiecode_rdw": "NLB1234567"}, {"type": "POLO", "referentiecode_rdw": "NLB7654321"}]
        return [RDW_ROW]


async def test_only_make_model_year_go_out(tmp_path):
    net = Net()
    r = recalls.Recalls(tmp_path, net)
    out = await r.lookup("Volkswagen", "Golf", 2019)
    assert {i["id"] for i in out["items"]} == {"19V001", "NLB1234567"} and out["items"][0]["date"] == "2020-01-15"
    for u in net.urls:
        q = parse_qs(urlsplit(u).query)
        assert urlsplit(u).hostname in recalls.HOSTS and set(q) <= {"make", "model", "modelYear", "$where", "$select", "$limit"}
        if "rdw" in u:
            assert "golf" not in u.lower()                                    # the Dutch register gets the make only
    again = recalls.Recalls(tmp_path, Net(fail=recalls.HOSTS)).view("volkswagen", "golf", 2019)
    assert again["total"] == 2 and again["asked_at"]                          # offline afterwards


async def test_a_chassis_number_is_refused_before_anything_is_sent(tmp_path):
    net = Net()
    with pytest.raises(BadRequest):
        await recalls.Recalls(tmp_path, net).lookup("Volkswagen", VIN, 2019)
    assert net.urls == []


async def test_one_register_down_is_said(tmp_path):
    out = await recalls.Recalls(tmp_path, Net(fail=("api.nhtsa.gov",))).lookup("Volkswagen", "Golf", 2019)
    assert out["errors"] == ["NHTSA"] and out["total"] == 1
    with pytest.raises(BadRequest):
        await recalls.Recalls(tmp_path, Net(fail=recalls.HOSTS)).lookup("Volkswagen", "Golf", 2019)


def test_another_host_is_refused():
    for url in ("https://example.org/x", "http://api.nhtsa.gov/x"):
        with pytest.raises(BadRequest):
            recalls.http_json(url)


@pytest.mark.parametrize("model, listed, fits", [("Golf", "GOLF SPORTSVAN", True), ("208", "2008", False), ("208", "208", True), ("3 serie", "3 SERIE", True), ("Astra", "ASTRA-K", True), ("C3", "C3 PICASSO", True), ("C3", "C30", False)])
def test_model_match(model, listed, fits):
    assert recalls._model_fits(model, listed) is fits


GATE = """<?xml version="1.0"?><Safety-Gate><notifications><caseNumber>SR/00001/26</caseNumber><publicationDate>05/12/2025</publicationDate><reference>https://ec.europa.eu/safety-gate-alerts/x</reference>
<category>Motor vehicles</category><brand>Opel</brand><name>Astra</name><danger>Brake hose</danger><measures>Recall</measures></notifications>
<notifications><caseNumber>SR/2</caseNumber><category>Toys</category><brand>Opel</brand></notifications></Safety-Gate>"""


async def test_files(app):
    r = await app.call("POST", "/recalls/file", data=GATE.encode())
    assert r["loaded"] == 1
    assert (await app.call("GET", "/recalls?make=Opel&model=Astra"))["items"][0]["text"] == "Brake hose"
    await app.call("POST", "/recalls/file", data=b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><a/>', status=400)
    await app.call("POST", "/recalls/file", data='<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE a [<!ENTITY b "c">]><notifications>&b;</notifications>'.encode("utf-16"), status=400)
    await app.call("POST", "/recalls/file", data=GATE.encode(), human=False, status=403)
    await app.call("POST", "/recalls/file", data=b"hallo", status=400)
    await app.call("POST", "/recalls/file", data=json.dumps([{"merk": "FIAT", "type": "PANDA", "referentiecode_rdw": "NLB1234567"}]).encode())
    await app.call("POST", "/recalls/file", data=json.dumps([RDW_ROW]).encode())
    assert (await app.call("GET", "/recalls?make=Fiat&model=Panda"))["items"][0]["id"] == "NLB1234567"


def test_a_model_unknown_in_america_is_no_error(monkeypatch):
    import io
    import urllib.error

    from autocan.service import community

    class Opener:
        def __init__(self, body): self.body = body
        def open(self, req, timeout): raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(self.body))
    monkeypatch.setattr(community, "opener", lambda: Opener(b'{"Count":0,"results":[]}'))
    assert recalls.nhtsa("Opel", "Astra", 2014, recalls.http_json) == []
    monkeypatch.setattr(community, "opener", lambda: Opener(b"kapot"))
    with pytest.raises(urllib.error.HTTPError):
        recalls.nhtsa("Opel", "Astra", 2014, recalls.http_json)
