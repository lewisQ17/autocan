import json
import os
import xml.etree.ElementTree as ET
from datetime import date, datetime

import pytest

from autocan.service.pdf_report import extract_text
from autocan.session.errors import BadRequest, NotFound
from autocan.v9.garage import documents, money
from autocan.v9.garage.books import Work

ME = {"name": "Garage Test", "street": "Dorp 1", "zip": "1000", "city": "Brussel", "vat": "BE 0403.019.261", "iban": "BE68 5390 0754 7034"}
CUST = {"name": "Klant NV", "street": "Kerkstraat 2", "zip": "2000", "city": "Antwerpen", "vat": "BE0403019261"}
LINES = [{"kind": "uren", "text": "Remmen vervangen", "qty": 1500, "price": 6555, "vat": 2100},
         {"kind": "onderdeel", "text": "Remblokken", "art": "RB-12", "qty": 1000, "price": 4999, "vat": 2100, "disc": 1000},
         {"kind": "overig", "text": "Boek", "qty": 1000, "price": 1000, "vat": 600}]


@pytest.fixture
def work(tmp_path):
    clock = [datetime(2027, 3, 1, 12).timestamp()]
    w = Work(tmp_path, clock=lambda: clock[0])
    w.clock = clock
    w.enable(True)
    return w


def a_job(w, lines=LINES, **cust):
    w.company(ME)
    c = w.customer_save({**CUST, **cust})
    car = w.car_save({"customer": c["id"], "name": "Testauto", "plate": "1-abc-234", "vin": "ZARFAEBN7J7000001"})
    return c, car, w.job_save({"customer": c["id"], "car": car["id"], "title": "Piept bij remmen", "lines": lines, "km": 50000})


def test_money_is_whole_cents_and_vat_goes_per_rate():
    lines = [money.clean_line(x) for x in LINES]
    assert [money.net(x) for x in lines] == [9833, 4499, 1000]          # 98.325 rounds up, 49.99 less 10 percent
    t = money.totals(lines)
    assert t["vat"] == [{"vat": 2100, "cat": "S", "base": 14332, "tax": 3010}, {"vat": 600, "cat": "S", "base": 1000, "tax": 60}]
    assert t["total"] == 14332 + 1000 + 3070
    assert money.half_up(-5, 10) == -1 and money.euro(-123456) == "-1234,56" and money.scaled(1500, 1000) == "1,5"
    for bad in ({"text": "x", "price": 1.5}, {"text": "x", "price": True}, {"text": "", "price": 1}, {"text": "x", "price": 1, "vat": 0, "cat": "S"}):
        with pytest.raises(BadRequest):
            money.clean_line(bad)


def test_vat_and_account_numbers_are_checked():
    assert money.clean_vat_no("be 0403.019.261") == "BE0403019261"
    assert money.clean_iban("BE68 5390 0754 7034") == "BE68539007547034"
    for bad in ("BE0403019262", "12345", "BE1"):
        with pytest.raises(BadRequest):
            money.clean_vat_no(bad)
    with pytest.raises(BadRequest):
        money.clean_iban("BE68 5390 0754 7035")
    ref = money.payment_ref(2027, 12)
    digits = "".join(c for c in ref if c.isdigit())
    assert ref.startswith("+++202/7000/") and int(digits[:10]) % 97 in (int(digits[10:]), int(digits[10:]) - 97)


def test_invoice_numbers_have_no_gaps_and_only_move_when_a_document_exists(work, monkeypatch):
    c, _car, job = a_job(work)
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": job["id"], "date": "2027-03-02"})     # the future
    a = work.issue("factuur", {"job": job["id"]})
    assert a["no"] == "F2027-0001" and a["due"] == "2027-03-31" and a["pay_ref"].startswith("+++202/7000/001")
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": job["id"]})                            # twice the same work
    j2 = work.job_save({"customer": c["id"], "title": "Nog iets", "lines": LINES[:1]})
    real = __import__("autocan.v9.garage.books", fromlist=["x"]).write_text_durable

    def full(path, text, **k):
        if "documenten" in str(path):
            raise OSError(28, "schijf vol")
        return real(path, text, **k)
    monkeypatch.setattr("autocan.v9.garage.books.write_text_durable", full)
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": j2["id"]})
    monkeypatch.setattr("autocan.v9.garage.books.write_text_durable", real)
    assert work.issue("factuur", {"job": j2["id"]})["no"] == "F2027-0002"
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": work.job_save({"customer": c["id"], "title": "x", "lines": LINES[:1]})["id"], "date": "2027-02-01"})
    assert work.ledger.check() == []
    again = Work(work.dir.parent, clock=lambda: work.clock[0])
    assert [d["no"] for d in again.documents("factuur")] == ["F2027-0002", "F2027-0001"] and again.ledger.check() == []


def test_finished_invoice_cannot_change_and_tampering_or_loss_is_seen(work):
    _c, _car, job = a_job(work)
    no = work.issue("factuur", {"job": job["id"]})["no"]
    work.job_save({"title": "Ander werk", "lines": LINES[:1]}, job["id"])
    work.company({"name": "Nieuwe naam"})
    work.customer_save({"name": "Andere naam"}, job["customer"])
    d = work.ledger.get(no)
    assert d["title"] == "Piept bij remmen" and d["company"]["name"] == "Garage Test" and d["customer"]["name"] == "Klant NV" and len(d["lines"]) == 3
    assert not hasattr(work.ledger, "update") and not hasattr(work.ledger, "delete")
    f = work.ledger.dir / f"{no}.json"
    assert not os.access(f, os.W_OK) or os.geteuid() == 0
    doc = json.loads(f.read_text())
    doc["totals"]["total"] = 1
    f.chmod(0o644)
    f.write_text(json.dumps(doc))
    w2 = Work(work.dir.parent)
    assert any("veranderd" in p for p in w2.ledger.check())
    f.unlink()
    w3 = Work(work.dir.parent, clock=lambda: work.clock[0])
    assert w3.ledger.next_seq("F", 2027, 1) == 2                             # a lost number is never handed out again


def test_lost_invoice_in_the_middle_is_named(work):
    c, _car, job = a_job(work)
    for _ in range(3):
        j = work.job_save({"customer": c["id"], "title": "x", "lines": LINES[:1]})
        work.issue("factuur", {"job": j["id"]})
    (work.ledger.dir / "F2027-0002.json").unlink()
    assert any("F2027-0002" in p for p in Work(work.dir.parent).ledger.check())


def test_credit_note_takes_back_part_then_rest_and_no_more(work):
    _c, _car, job = a_job(work)
    inv = work.issue("factuur", {"job": job["id"]})
    with pytest.raises(BadRequest):
        work.issue("credit", {"of": inv["no"]})                              # a reason is needed
    cn = work.issue("credit", {"of": inv["no"], "note": "Boek terug", "lines": [{"i": 2, "qty": 1000}]})
    assert cn["no"] == "C2027-0001" and cn["totals"]["total"] == 1060 and cn["of_date"] == inv["date"]
    with pytest.raises(BadRequest):
        work.issue("credit", {"of": inv["no"], "note": "nog eens", "lines": [{"i": 2, "qty": 1}]})
    assert work.job(job["id"])["invoiced"] is True
    work.issue("credit", {"of": inv["no"], "note": "Alles terug"})
    row = work.document(inv["no"])
    assert row["left"] == 0 and row["can_credit"] == [0, 0, 0] and work.job(job["id"])["invoiced"] is False
    with pytest.raises(BadRequest):
        work.issue("credit", {"of": inv["no"], "note": "te veel"})
    assert work.issue("factuur", {"job": job["id"]})["no"] == "F2027-0002"


def test_payments_and_overdue(work):
    _c, _car, job = a_job(work)
    inv = work.issue("factuur", {"job": job["id"]})
    half = work.pay(inv["no"], {"cents": 1000, "how": "contant"})
    assert half["left"] == inv["totals"]["total"] - 1000
    with pytest.raises(BadRequest):
        work.pay(inv["no"], {"cents": half["left"] + 1})
    work.clock[0] += 40 * 86400
    assert work.overview()["late"] == 1
    assert work.pay(inv["no"], {})["left"] == 0
    assert work.overview()["open"] == 0 and work.overview()["late"] == 0


def test_first_number_follows_earlier_bookkeeping_but_only_before_the_first_invoice(work):
    _c, _car, job = a_job(work)
    work.company({"first_invoice": 42})
    assert work.issue("factuur", {"job": job["id"]})["no"] == "F2027-0042"
    with pytest.raises(BadRequest):
        work.company({"first_invoice": 7})
    assert work.ledger.check() == []


def test_invoice_needs_addresses_and_vat_numbers_when_vat_is_shifted(work):
    c = work.customer_save({"name": "Jan"})
    j = work.job_save({"customer": c["id"], "title": "x", "lines": [{"text": "a", "price": 100, "vat": 0, "cat": "AE"}]})
    with pytest.raises(BadRequest):
        work.issue("offerte", {"job": j["id"]})                              # own details missing
    work.company(ME)
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": j["id"]})                              # address of the customer
    work.customer_save({"street": "A 1", "zip": "1", "city": "B"}, c["id"])
    with pytest.raises(BadRequest):
        work.issue("factuur", {"job": j["id"]})                              # no VAT number of the customer


def test_customer_export_and_erase_keep_only_the_invoices(work):
    c, _car, job = a_job(work)
    work.issue("offerte", {"job": job["id"]})
    inv = work.issue("factuur", {"job": job["id"]})
    out = work.customer_export(c["id"])
    assert len(out["cars"]) == 1 and len(out["jobs"]) == 1 and len(out["documents"]) == 2 and out["customer"]["name"] == "Klant NV"
    gone = work.customer_erase(c["id"])
    assert gone["kept"] == [inv["no"]] and gone["cars"] == 1 and gone["jobs"] == 1 and gone["estimates"] == 1
    with pytest.raises(NotFound):
        work.customer(c["id"])
    text = (work.dir / "werk.json").read_text()
    assert "Klant NV" not in text and "ZARFAEBN7J7000001" not in text
    assert Work(work.dir.parent).ledger.check() == []


def test_ubl_invoice_and_credit_note(work):
    _c, _car, job = a_job(work)
    inv = work.issue("factuur", {"job": job["id"]})
    root = ET.fromstring(documents.ubl(work.ledger.get(inv["no"])))
    ns = documents.NS
    one = lambda p: root.find(p, ns).text  # noqa: E731
    assert root.tag.endswith("Invoice") and one("cbc:InvoiceTypeCode") == "380" and one("cbc:ID") == inv["no"]
    assert one("cac:AccountingSupplierParty/cac:Party/cbc:EndpointID") == "0403019261"
    assert one("cac:LegalMonetaryTotal/cbc:PayableAmount") == money.euro(inv["totals"]["total"], ".")
    line = root.findall("cac:InvoiceLine", ns)
    assert line[0].find("cbc:InvoicedQuantity", ns).text == "1.5" and line[0].find("cbc:InvoicedQuantity", ns).get("unitCode") == "HUR"
    assert line[1].find("cac:AllowanceCharge/cbc:Amount", ns).text == "5.00"
    for s in root.findall("cac:TaxTotal/cac:TaxSubtotal", ns):
        base, tax, pct = (float(s.find(p, ns).text) for p in ("cbc:TaxableAmount", "cbc:TaxAmount", "cac:TaxCategory/cbc:Percent"))
        assert abs(base * pct / 100 - tax) <= 0.005001
    cn = work.issue("credit", {"of": inv["no"], "note": "terug"})
    croot = ET.fromstring(documents.ubl(work.ledger.get(cn["no"])))
    assert croot.tag.endswith("CreditNote") and croot.find("cac:BillingReference/cac:InvoiceDocumentReference/cbc:ID", ns).text == inv["no"]
    assert croot.find("cac:CreditNoteLine/cbc:CreditedQuantity", ns) is not None
    if os.environ.get("AUTOCAN_UBL_OUT"):                                     # files for a check against the official schema
        for d in (inv, cn):
            with open(os.path.join(os.environ["AUTOCAN_UBL_OUT"], d["no"] + ".xml"), "wb") as fh:
                fh.write(documents.ubl(work.ledger.get(d["no"])))


def test_private_person_gets_no_e_invoice(work):
    _c, _car, job = a_job(work, vat="")
    inv = work.issue("factuur", {"job": job["id"]})
    with pytest.raises(BadRequest):
        documents.ubl(work.ledger.get(inv["no"]))


def test_pdf_and_csv(work):
    _c, _car, job = a_job(work, name="Łukasz =SUM(A1)")
    work.company({"terms": "Onze eigen voorwaarden."})
    inv = work.issue("factuur", {"job": job["id"]})
    text = "\n".join(extract_text(documents.document_pdf(work.ledger.get(inv["no"]))))
    for part in (inv["no"], "Lukasz", "Onze eigen voorwaarden.", "184,02", inv["pay_ref"], "BE68 5390 0754 7034", "1-ABC-234"):
        assert part in text
    job_text = "\n".join(extract_text(documents.job_pdf(work.job(job["id"]), work.company(), ["Scan: P0420"], prices=False)))
    assert "Scan: P0420" in job_text and "65,55" not in job_text
    work.issue("credit", {"of": inv["no"], "note": "terug"})
    rows = documents.ledger_csv(list(work.ledger.all().values())).splitlines()
    assert len(rows) == 5 and rows[0].startswith("\ufeffNummer;")
    nets = [r.split(";")[10] for r in rows[1:]]
    assert nets.count("143,32") == 1 and nets.count("-143,32") == 1
    assert documents.safe_cell("=1+1") == "'=1+1" and documents.safe_cell("-12,50") == "-12,50"


def test_links_are_references_and_cars_belong_to_one_customer(work):
    c, car, job = a_job(work)
    j = work.job_save({"links": {"reports": ["abcdef012345", "../x"], "scans": [{"vin": "ZARFAEBN7J7000001", "t": 5.5, "codes": ["P0420"]}]}}, job["id"])
    assert j["links"] == {"reports": ["abcdef012345"], "scans": [{"vin": "ZARFAEBN7J7000001", "t": 5.5}]}
    other = work.customer_save({"name": "Ander"})
    with pytest.raises(BadRequest):
        work.job_save({"customer": other["id"], "car": car["id"], "title": "x"})
    with pytest.raises(BadRequest):
        work.car_save({"customer": other["id"], "name": "Kopie", "vin": "ZARFAEBN7J7000001"})
    assert work.owner_of("ZARFAEBN7J7000001")["customer"] == "Klant NV" and work.owner_of(None) is None
    assert work.customers("1abc234")[0]["id"] == c["id"] and work.car_save({"km": 1}, car["id"])["km"] == 1
    assert date.fromisoformat(work.job_save({"agreed": {"by": "Jan", "how": "mail"}}, job["id"])["agreed"]["date"])


async def test_routes_are_private_and_work_end_to_end(app):
    for path in ("work", "fleet", "costs", "work/customers"):
        await app("GET", path, status=403, headers={})
    await app("PUT", "work", {"enabled": True}, status=403, headers={"X-AutoCAN-UI": app.h["X-AutoCAN-UI"]})      # no Origin
    assert (await app("GET", "work")) == {"enabled": False}
    await app("PUT", "work", {"enabled": True})
    await app("PUT", "work/company", ME)
    c = await app("POST", "work/customers", CUST)
    await app.s.connect({"kind": "simulator", "options": {"parked": True}})
    await app.scan()
    seen = await app("GET", "work/connected")
    assert len(seen["vin"]) == 17
    car = await app("POST", "work/cars", {**seen, "name": "Auto", "customer": c["id"]})
    job = await app("POST", "work/jobs", {"customer": c["id"], "car": car["id"], "title": "Nakijken", "lines": LINES})
    assert job["linked"]["can_scans"]
    job = await app("PUT", f"work/jobs/{job['id']}", {"links": {"scans": job["linked"]["can_scans"][:1]}})
    assert job["linked"]["scans"][0]["gone"] is False and job["linked"]["scans"][0]["codes"]
    assert "codes" not in (app.s.home / "garagewerk/werk.json").read_text()
    inv = await app("POST", "work/issue", {"kind": "factuur", "job": job["id"]})
    assert (await app("GET", f"work/documents/{inv['no']}/pdf", raw=True)).startswith(b"%PDF")
    assert b"<Invoice" in await app("GET", f"work/documents/{inv['no']}/xml", raw=True)
    assert (await app("GET", f"work/jobs/{job['id']}/pdf", raw=True)).startswith(b"%PDF")
    await app("DELETE", f"work/documents/{inv['no']}", status=404)             # no such way: a finished document has no change or delete
    await app("PUT", f"work/documents/{inv['no']}", {}, status=404)
    assert inv["no"].encode() in await app("GET", "work/ledger.csv?year=" + inv["date"][:4], raw=True)
    assert (await app("GET", "work"))["connected"]["customer"] == "Klant NV"
    assert app.s.extras.garage.list()["cars"] == []                            # customers' cars never enter the list agents can read
    hist = app.s.insights.hist_dir / f"{car['vin']}.json"
    kept = hist.read_bytes()
    assert car["vin"] in (await app("GET", f"work/customers/{c['id']}/export"))["scans"]
    hist.unlink()
    assert (await app("GET", f"work/jobs/{job['id']}"))["linked"]["scans"][0]["gone"] is True
    hist.write_bytes(kept)
    from autocan.v9.networks import known
    app.s.health_book.add(car["vin"], "ev", {"t": 1.0})
    known.remember(car["vin"], [0x1010])
    app.s.giulia_visits.store.data[car["vin"]] = {"t": 1}
    assert set((await app("GET", f"work/customers/{c['id']}/export"))["measured"][car["vin"]]) == {"health", "module_addresses", "first_visit"}
    (app.s.home / "reservekopie").mkdir()
    (app.s.home / "reservekopie/autocan-reserve-20270101-000000.zip").write_bytes(b"x")
    r = await app("DELETE", f"work/customers/{c['id']}")
    assert r["backups"] == 1 and not app.s.health_book.car(car["vin"]) and not known.recall(car["vin"]) and car["vin"] not in app.s.giulia_visits.store.data
    assert r["kept"] == [inv["no"]] and r["scans"] == 1 and not hist.exists() and r["also_at_tuning"] is False


async def test_take_over_customers_from_tuning(app):
    await app("PUT", "work", {"enabled": True})
    await app("POST", "/api/tune/workshop/customers", {"name": "Piet", "email": "p@example.org"})
    assert (await app("GET", "work"))["at_tuning"] == 1
    assert (await app("POST", "work/customers/take-over", {}))["added"] == 1
    assert (await app("POST", "work/customers/take-over", {}))["added"] == 0


@pytest.mark.parametrize("line", [
    {"text": "deel", "qty": 3000, "price": 160, "vat": 2100}, {"text": "deel", "qty": 4000, "price": 125, "vat": 2100},
    {"text": "deel", "qty": 3000, "price": 4999, "vat": 2100, "disc": 1000}, {"text": "uur", "qty": 1750, "price": 7333, "vat": 600}])
def test_credit_notes_in_parts_add_up_to_the_invoice_to_the_cent(work, line):
    _c, _car, job = a_job(work, lines=[line, LINES[0]])
    inv = work.issue("factuur", {"job": job["id"]})
    notes, qty = [], inv["lines"][0]["qty"]
    for part in [*[min(1000, qty - q) for q in range(0, qty, 1000)]]:
        notes.append(work.issue("credit", {"of": inv["no"], "note": "deel terug", "lines": [{"i": 0, "qty": part}]}))
    assert work.job(job["id"])["invoiced"] is True
    notes.append(work.issue("credit", {"of": inv["no"], "note": "rest terug"}))
    for k in ("net", "tax", "total"):
        assert sum(n["totals"][k] for n in notes) == inv["totals"][k]
    for n in notes:
        assert sum(money.net(ln) for ln in n["lines"]) == n["totals"]["net"]
    assert work.document(inv["no"])["left"] == 0 and work.job(job["id"])["invoiced"] is False


async def test_the_log_names_no_customer(app, caplog):
    await app("PUT", "work", {"enabled": True})
    a = await app("POST", "work/customers", {"name": "Jan Geheim"})
    b = await app("POST", "work/customers", {"name": "Piet"})
    await app("POST", "work/cars", {"customer": a["id"], "name": "x", "vin": "ZARFAEBN7J7000001"})
    await app("POST", "work/cars", {"customer": b["id"], "name": "y", "vin": "ZARFAEBN7J7000001"}, status=400)
    assert "tekst weggelaten" in caplog.text and "Geheim" not in caplog.text


def test_all_invoices_gone_is_noticed(work):
    _c, _car, job = a_job(work)
    inv = work.issue("factuur", {"job": job["id"]})
    f = work.ledger.dir / f"{inv['no']}.json"
    f.chmod(0o644)
    f.unlink()
    assert any(inv["no"] in p for p in Work(work.dir.parent, clock=lambda: work.clock[0]).ledger.check())
