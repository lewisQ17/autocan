"""What a finished document, a job card and the bookkeeping look like outside AutoCAN: PDF, CSV and the European e-invoice file.

The e-invoice is UBL 2.1 as Peppol BIS Billing 3.0 describes it (https://docs.peppol.eu/poacc/billing/3.0/, May 2026). AutoCAN only makes the
file: sending needs an access point, and nothing here claims to be certified bookkeeping. All texts that bind a customer (terms, why there is
no VAT) are the garage's own words.
"""
from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
from typing import Any

from ...i18n import t as _t
from ...service.pdf_report import PdfWriter
from ...session.errors import BadRequest
from . import money
from .money import euro, scaled



def title_of(kind: str) -> str:
    return {"offerte": _t("Offerte"), "factuur": _t("Factuur"), "credit": _t("Creditnota")}[kind]


def no_vat_reason(cat: str, doc: dict) -> str:
    own = doc["company"].get("no_vat_text") or ""
    return {"AE": _t("Btw verlegd naar de klant"), "K": _t("Levering binnen de EU"), "E": own or _t("Vrij van btw"), "Z": _t("Nultarief")}[cat]


def _dates(iso: str | None) -> str:
    return "-".join(reversed(iso.split("-"))) if iso else "-"


def _who(c: dict) -> list[str]:
    return [x for x in (c["name"], c.get("street"), f"{c.get('zip', '')} {c.get('city', '')}".strip() + (f" ({c['country']})" if c.get("country") else ""),
                        _t("Btw-nummer {no}", no=c["vat"]) if c.get("vat") else "", c.get("reg") and not c.get("vat") and c["reg"],
                        c.get("email"), c.get("phone")) if x]


def document_pdf(doc: dict) -> bytes:
    kind, tot = doc["kind"], doc["totals"]
    pdf = PdfWriter(f"{title_of(kind)} {doc['no']}", footer=f"{doc['company']['name']} - {title_of(kind)} {doc['no']}")
    pdf.text(f"{title_of(kind)} {doc['no']}", 18, True, gap=6)
    facts = [_t("Datum: {d}", d=_dates(doc["date"]))]
    if kind == "factuur":
        facts.append(_t("Te betalen voor: {d}", d=_dates(doc["due"])))
    elif kind == "offerte":
        facts.append(_t("Geldig tot: {d}", d=_dates(doc["due"])))
    else:
        facts.append(_t("Bij factuur {no} van {d}", no=doc["of"], d=_dates(doc["of_date"])))
    if doc["customer"].get("ref"):
        facts.append(_t("Uw referentie: {ref}", ref=doc["customer"]["ref"]))
    pdf.text("   ".join(facts), 10, gap=8)
    pdf.columns([(_t("Van"), _who(doc["company"])), (_t("Gericht aan"), _who(doc["customer"]))])
    car = doc.get("car")
    if car:
        pdf.text("   ".join(x for x in (_t("Auto: {name}", name=car["name"]), car["plate"], car["vin"],
                                        f"{car['km']} km" if car.get("km") is not None else "") if x), 10, gap=2)
    pdf.text(doc["title"], 10, True, gap=6)
    lines(pdf, doc["lines"])
    rows = [[_t("Totaal zonder btw"), euro(tot["net"])]]
    for g in tot["vat"]:
        label = (_t("Btw {rate} % op {base}", rate=scaled(g["vat"], 100), base=euro(g["base"])) if g["cat"] == "S" else
                 _t("{why}: geen btw op {base}", why=no_vat_reason(g["cat"], doc), base=euro(g["base"])))
        rows.append([label, euro(g["tax"])])
    pdf.table([_t("Samen"), "EUR"], [*rows, [_t("Totaal met btw"), euro(tot["total"])]], [5, 1.4], align="lr", bold_last=True)
    if doc.get("note"):
        pdf.text((_t("Reden: {note}", note=doc["note"]) if kind == "credit" else doc["note"]), 10, gap=6)
    if kind == "factuur" and doc["company"].get("iban"):
        pdf.text(_t("Betaal {total} EUR op {iban} met vermelding van {ref}.", total=euro(tot["total"]), iban=" ".join(doc["company"]["iban"][i:i + 4] for i in range(0, 34, 4)).strip(),
                    ref=doc.get("pay_ref") or doc["no"]), 10, True, gap=6)
    for p in (doc["company"].get("terms") or "").split("\n"):
        pdf.text(p, 8.5)
    if kind == "offerte":
        pdf.space(24)
        pdf.text(_t("Akkoord: naam, datum en handtekening") + "  ______________________________", 10)
    return pdf.to_bytes()


def lines(pdf: PdfWriter, rows: list[dict], prices: bool = True) -> None:
    def what(ln: dict) -> str:
        return " ".join(x for x in (ln["text"], f"({ln['art']})" if ln["art"] else "") if x)
    if not prices:
        pdf.table([_t("Werk of onderdeel"), _t("Aantal"), _t("Gedaan")], [[what(x), qty(x), ""] for x in rows], [6, 1.2, 1], align="lrl")
        return
    disc = any(x["disc"] for x in rows)
    head = [_t("Omschrijving"), _t("Aantal"), _t("Prijs"), *([_t("Korting")] if disc else []), _t("Btw"), _t("Bedrag")]
    pdf.table(head, [[what(x), qty(x), euro(x["price"]), *([f"{scaled(x['disc'], 100)} %" if x["disc"] else ""] if disc else []),
                      f"{scaled(x['vat'], 100)} %", euro(money.net(x))] for x in rows],
              [5, 1.1, 1.2, *([1.1] if disc else []), 0.9, 1.4], align="l" + "r" * (len(head) - 1))


def qty(ln: dict) -> str:
    return scaled(ln["qty"], 1000) + (" " + _t("uur") if ln["kind"] == "uren" else "")


def job_pdf(job: dict, company: dict, linked: list[str], prices: bool) -> bytes:
    pdf = PdfWriter(f"{_t('Werkkaart')} {job['no']}", footer=f"{company.get('name') or 'AutoCAN'} - {_t('Werkkaart')} {job['no']}")
    pdf.text(f"{_t('Werkkaart')} {job['no']}", 18, True, gap=6)
    car = job.get("car_info") or {}
    pdf.text(_t("Klant: {name}", name=job["customer_name"]), 10)
    if car:
        pdf.text("   ".join(x for x in (_t("Auto: {name}", name=car["name"]), car["plate"], car["vin"]) if x), 10)
    pdf.text("   ".join(x for x in (_t("Kilometerstand: {km}", km=job["km"] if job.get("km") is not None else "........"),
                                    _t("Gepland: {d}", d=_dates(job["planned"])) if job.get("planned") else "") if x), 10, gap=6)
    pdf.heading(_t("Wat er moet gebeuren"))
    pdf.text(job["title"], 11, True)
    for p in job["work"].split("\n"):
        pdf.text(p, 10)
    if job["lines"]:
        pdf.space()
        lines(pdf, job["lines"], prices)
        if prices:
            pdf.text(_t("Totaal met btw: {total} EUR", total=euro(job["totals"]["total"])), 10, True)
    if linked:
        pdf.heading(_t("Metingen bij deze kaart"))
        for s in linked:
            pdf.text(s, 10)
    a = job.get("agreed")
    pdf.heading(_t("Akkoord"))
    if a:
        pdf.text(_t("{by} gaf akkoord op {d} ({how}).", by=a["by"], d=_dates(a["date"]), how=agreed_how(a["how"]))
                 + (" " + _t("Tot {total} EUR met btw.", total=euro(a["total"])) if a.get("total") is not None else ""), 10)
    pdf.space(24)
    pdf.text(_t("Datum en handtekening klant") + "  ______________________________", 10)
    return pdf.to_bytes()


def agreed_how(how: str) -> str:
    return {"handtekening": _t("handtekening"), "mail": _t("mail"), "telefoon": _t("telefoon"), "mondeling": _t("mondeling")}[how]


def safe_cell(v: Any) -> Any:
    """A text that starts like a formula gets a quote in front: a spreadsheet must never run what a customer typed."""
    return "'" + v if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r") and not v.lstrip("-").replace(",", "").isdigit() else v


def csv_text(head: list[str], rows: list[list[Any]]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";", lineterminator="\r\n")
    w.writerow(head)
    w.writerows([safe_cell("" if c is None else c) for c in r] for r in rows)
    return "\ufeff" + buf.getvalue()


def ledger_csv(docs: list[dict]) -> str:
    """One row per document and VAT rate; a credit note counts negative. Semicolon and decimal comma, as Belgian and Dutch programs expect."""
    rows = []
    for d in sorted(docs, key=lambda d: (d["date"], d["no"])):
        sign = -1 if d["kind"] == "credit" else 1
        for g in d["totals"]["vat"]:
            rows.append([d["no"], title_of(d["kind"]), d["date"], d.get("due"), d.get("of"), d["customer"]["name"], d["customer"].get("vat"),
                         d["customer"].get("country"), scaled(g["vat"], 100), "" if g["cat"] == "S" else no_vat_reason(g["cat"], d),
                         euro(sign * g["base"]), euro(sign * g["tax"]), euro(sign * (g["base"] + g["tax"])), d.get("pay_ref")])
    return csv_text([_t("Nummer"), _t("Soort"), _t("Datum"), _t("Vervaldag"), _t("Bij factuur"), _t("Klant"), _t("Btw-nummer"), _t("Land"), _t("Btw-tarief"),
                     _t("Geen btw omdat"), _t("Zonder btw"), _t("Btw"), _t("Met btw"), _t("Mededeling")], rows)


# ---- e-invoice ---------------------------------------------------------------------------------------------------
NS = {"cac": "urn:oasis:names:specification:ubl:schema:xsd:CommonAggregateComponents-2",
      "cbc": "urn:oasis:names:specification:ubl:schema:xsd:CommonBasicComponents-2"}
# electronic address scheme per country where the VAT number itself is the address (Peppol code list EAS); others fill in their own address
EAS_VAT = {"NL": "9944", "FR": "9957", "DE": "9930", "LU": "9938"}


def _endpoint(c: dict, whose: str) -> tuple[str, str]:
    if c.get("peppol"):
        scheme, _, no = c["peppol"].partition(":")
        return scheme, no
    vat = c.get("vat") or ""
    if vat.startswith("BE"):
        return "0208", vat[2:]
    if vat[:2] in EAS_VAT:
        return EAS_VAT[vat[:2]], vat
    raise BadRequest(_t("Voor een e-factuur is een btw-nummer of Peppol-adres van {who} nodig. Een particulier krijgt een gewone factuur.", who=whose))


def ubl(doc: dict) -> bytes:
    if doc["kind"] == "offerte":
        raise BadRequest(_t("Een e-factuur bestaat alleen voor een factuur of creditnota."))
    credit = doc["kind"] == "credit"
    me, cust, tot = doc["company"], doc["customer"], doc["totals"]
    if not me.get("vat"):
        raise BadRequest(_t("Vul eerst je btw-nummer in bij Mijn zaak. Deze factuur is zonder btw-nummer gemaakt."))
    for p, u in (*NS.items(), ("", f"urn:oasis:names:specification:ubl:schema:xsd:{'CreditNote' if credit else 'Invoice'}-2")):
        ET.register_namespace(p, u)
    root = ET.Element(f"{{{u}}}{'CreditNote' if credit else 'Invoice'}")

    def a(parent: ET.Element, name: str) -> ET.Element:
        return ET.SubElement(parent, f"{{{NS['cac']}}}{name}")

    def b(parent: ET.Element, name: str, value: Any, **attr: str) -> None:
        ET.SubElement(parent, f"{{{NS['cbc']}}}{name}", attr).text = str(value)

    def amount(parent: ET.Element, name: str, cents: int) -> None:
        b(parent, name, euro(cents, "."), currencyID="EUR")

    def address(parent: ET.Element, name: str, c: dict) -> None:
        p = a(parent, name)
        for k, tag in (("street", "StreetName"), ("city", "CityName"), ("zip", "PostalZone")):
            if c.get(k):
                b(p, tag, c[k])
        b(a(p, "Country"), "IdentificationCode", c["country"])

    def category(parent: ET.Element, name: str, rate: int, cat: str, reason: bool) -> None:
        p = a(parent, name)
        b(p, "ID", cat)
        b(p, "Percent", scaled(rate, 100, "."))
        if reason and cat not in ("S", "Z"):
            if cat in ("AE", "K"):
                b(p, "TaxExemptionReasonCode", "VATEX-EU-AE" if cat == "AE" else "VATEX-EU-IC")
            b(p, "TaxExemptionReason", no_vat_reason(cat, doc))
        b(a(p, "TaxScheme"), "ID", "VAT")

    def party(name: str, c: dict, whose: str) -> None:
        p = a(a(root, name), "Party")
        scheme, no = _endpoint(c, whose)
        b(p, "EndpointID", no, schemeID=scheme)
        b(a(p, "PartyName"), "Name", c["name"])
        address(p, "PostalAddress", c)
        if c.get("vat"):
            t = a(p, "PartyTaxScheme")
            b(t, "CompanyID", c["vat"])
            b(a(t, "TaxScheme"), "ID", "VAT")
        le = a(p, "PartyLegalEntity")
        b(le, "RegistrationName", c["name"])
        if (c.get("vat") or "").startswith("BE"):
            b(le, "CompanyID", c["vat"][2:], schemeID="0208")
        elif c.get("reg"):
            b(le, "CompanyID", c["reg"])
        if c.get("email"):
            b(a(p, "Contact"), "ElectronicMail", c["email"])

    b(root, "CustomizationID", "urn:cen.eu:en16931:2017#compliant#urn:fdc:peppol.eu:2017:poacc:billing:3.0")
    b(root, "ProfileID", "urn:fdc:peppol.eu:2017:poacc:billing:01:1.0")
    b(root, "ID", doc["no"])
    b(root, "IssueDate", doc["date"])
    if not credit:
        b(root, "DueDate", doc["due"])
    b(root, "CreditNoteTypeCode" if credit else "InvoiceTypeCode", 381 if credit else 380)
    if doc.get("note"):
        b(root, "Note", doc["note"].replace("\n", " "))
    b(root, "DocumentCurrencyCode", "EUR")
    b(root, "BuyerReference", cust.get("ref") or doc.get("job_no") or doc["no"])
    if credit:
        ref = a(a(root, "BillingReference"), "InvoiceDocumentReference")
        b(ref, "ID", doc["of"])
        b(ref, "IssueDate", doc["of_date"])
    party("AccountingSupplierParty", me, _t("je zaak"))
    party("AccountingCustomerParty", cust, _t("de klant"))
    if any(g["cat"] == "K" for g in tot["vat"]):
        d = a(root, "Delivery")
        b(d, "ActualDeliveryDate", doc["date"])
        address(a(d, "DeliveryLocation"), "Address", cust)
    if me.get("iban"):
        pm = a(root, "PaymentMeans")
        b(pm, "PaymentMeansCode", 30)
        b(pm, "PaymentID", doc.get("pay_ref") or doc["no"])
        b(a(pm, "PayeeFinancialAccount"), "ID", me["iban"])
    if me.get("terms"):
        b(a(root, "PaymentTerms"), "Note", me["terms"].replace("\n", " "))
    tax = a(root, "TaxTotal")
    amount(tax, "TaxAmount", tot["tax"])
    for g in tot["vat"]:
        s = a(tax, "TaxSubtotal")
        amount(s, "TaxableAmount", g["base"])
        amount(s, "TaxAmount", g["tax"])
        category(s, "TaxCategory", g["vat"], g["cat"], True)
    lm = a(root, "LegalMonetaryTotal")
    for tag, c in (("LineExtensionAmount", tot["net"]), ("TaxExclusiveAmount", tot["net"]), ("TaxInclusiveAmount", tot["total"]), ("PayableAmount", tot["total"])):
        amount(lm, tag, c)
    for i, ln in enumerate(doc["lines"], 1):
        el = a(root, "CreditNoteLine" if credit else "InvoiceLine")
        b(el, "ID", i)
        b(el, "CreditedQuantity" if credit else "InvoicedQuantity", scaled(ln["qty"], 1000, "."), unitCode="HUR" if ln["kind"] == "uren" else "C62")
        amount(el, "LineExtensionAmount", money.net(ln))
        if ln["disc"]:
            al = a(el, "AllowanceCharge")
            b(al, "ChargeIndicator", "false")
            b(al, "AllowanceChargeReasonCode", 95)
            b(al, "AllowanceChargeReason", _t("Korting"))
            b(al, "MultiplierFactorNumeric", scaled(ln["disc"], 100, "."))
            amount(al, "Amount", money.discount(ln))
            amount(al, "BaseAmount", money.gross(ln))
        item = a(el, "Item")
        b(item, "Name", ln["text"])
        if ln["art"]:
            b(a(item, "SellersItemIdentification"), "ID", ln["art"])
        category(item, "ClassifiedTaxCategory", ln["vat"], ln["cat"], False)
        amount(a(el, "Price"), "PriceAmount", ln["price"])
    ET.indent(root)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
