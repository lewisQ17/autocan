"""Amounts of the garage part: integer cents, quantities in thousandths, VAT and discount in hundredths of a percent.

Never a float in a total. Lines carry their own VAT rate; the VAT itself is calculated once per rate over the sum of its lines, which
is what the European e-invoice standard (EN 16931) asks for. Half a cent rounds away from zero.
"""
from __future__ import annotations

import re
from typing import Any

from ...i18n import t as _t
from ...session.errors import BadRequest

KINDS = ("uren", "onderdeel", "overig")
# why a line carries 0 % VAT: EN 16931 category -> needs a VAT number of the customer
NO_VAT = {"Z": False, "E": False, "AE": True, "K": True}
MAX_CENTS = 1_000_000_00           # one unit price; a typing error should not become an invoice
MAX_QTY = 1_000_000                # thousandths: 1000 units


def half_up(n: int, d: int) -> int:
    q, r = divmod(abs(n), d)
    q += 2 * r >= d
    return q if n >= 0 else -q


def whole(v: Any, what: str, lo: int, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise BadRequest(_t("{what} klopt niet.", what=what))
    return v


def words(v: Any, what: str, n: int, *, need: bool = False, lines: bool = False) -> str:
    if v is not None and not isinstance(v, str):
        raise BadRequest(_t("{what} moet tekst zijn.", what=what))
    s = re.sub(r"[^\S\n]+", " ", re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", v or "")).strip() if lines else " ".join((v or "").split())
    if need and not s:
        raise BadRequest(_t("{what} is verplicht.", what=what))
    if len(s) > n:
        raise BadRequest(_t("{what} is te lang: hoogstens {n} tekens.", what=what, n=n))
    return s


def clean_line(b: Any) -> dict:
    """One line of a job: {kind, text, art, qty (1/1000), price (cents, without VAT), vat (1/100 %), cat, disc (1/100 %)}."""
    if not isinstance(b, dict):
        raise BadRequest(_t("Een regel klopt niet."))
    kind = b.get("kind", "onderdeel")
    if kind not in KINDS:
        raise BadRequest(_t("Kies uren, onderdeel of overig."))
    vat = whole(b.get("vat", 2100), _t("Het btw-tarief"), 0, 3000)
    cat = "S" if vat else b.get("cat") or "Z"
    if not vat and cat not in NO_VAT:
        raise BadRequest(_t("Kies waarom er geen btw op deze regel staat."))
    return {"kind": kind, "text": words(b.get("text"), _t("De omschrijving"), 200, need=True), "art": words(b.get("art"), _t("Het artikelnummer"), 40),
            "qty": whole(b.get("qty", 1000), _t("Het aantal"), 1, MAX_QTY), "price": whole(b.get("price"), _t("De prijs"), 0, MAX_CENTS),
            "vat": vat, "cat": cat, "disc": whole(b.get("disc", 0), _t("De korting"), 0, 10000)}


def gross(ln: dict) -> int:
    return half_up(ln["qty"] * ln["price"], 1000)


def discount(ln: dict) -> int:
    return half_up(gross(ln) * ln["disc"], 10000)


def net(ln: dict) -> int:
    """`net` on a line is the rest of a credit note that takes back the last of an invoice; otherwise quantity x price less the discount."""
    return ln["net"] if "net" in ln else gross(ln) - discount(ln)


def totals(lines: list[dict], tax_of: dict[tuple[int, str], int] | None = None) -> dict:
    """Totals per VAT rate. `tax_of` gives the VAT of a rate that is a rest instead of a percentage (see Work._credit)."""
    groups: dict[tuple[int, str], int] = {}
    for ln in lines:
        k = (ln["vat"], ln["cat"])
        groups[k] = groups.get(k, 0) + net(ln)
    vat = [{"vat": r, "cat": c, "base": base, "tax": (tax_of or {}).get((r, c), half_up(base * r, 10000))} for (r, c), base in sorted(groups.items(), reverse=True)]
    base, tax = sum(g["base"] for g in vat), sum(g["tax"] for g in vat)
    return {"vat": vat, "net": base, "tax": tax, "total": base + tax}


def euro(cents: int, sep: str = ",") -> str:
    """1234567 -> '12345,67' (no thousands mark: the same text goes into tables and bookkeeping files)."""
    a = abs(cents)
    return f"{'-' if cents < 0 else ''}{a // 100}{sep}{a % 100:02d}"


def scaled(v: int, unit: int, sep: str = ",") -> str:
    """1500 thousandths -> '1,5'; 2100 hundredths of a percent -> '21'."""
    whole_, rest = divmod(abs(v), unit)
    frac = f"{rest:0{len(str(unit)) - 1}d}".rstrip("0")
    return ("-" if v < 0 else "") + str(whole_) + (sep + frac if frac else "")




def clean_vat_no(v: Any) -> str:
    """VAT number without spaces and dots. A Belgian number is checked with its own check digits; of other countries only the shape."""
    s = re.sub(r"[\s.\-]", "", words(v, _t("Het btw-nummer"), 40)).upper()
    if not s:
        return ""
    if not re.match(r"^[A-Z]{2}[A-Z0-9+*]{2,13}$", s):
        raise BadRequest(_t("Een btw-nummer begint met twee letters van het land, bijvoorbeeld BE of NL."))
    if s.startswith("BE"):
        d = s[2:].zfill(10)
        if not d.isdigit() or len(d) != 10 or int(d[:8]) == 0 or 97 - int(d[:8]) % 97 != int(d[8:]):
            raise BadRequest(_t("Dit Belgische btw-nummer klopt niet: de controlecijfers passen er niet bij."))
        return "BE" + d
    return s


def clean_iban(v: Any) -> str:
    s = re.sub(r"\s", "", words(v, _t("Het rekeningnummer"), 50)).upper()
    if not s:
        return ""
    if not re.match(r"^[A-Z]{2}\d{2}[A-Z0-9]{10,30}$", s) or int("".join(str(int(c, 36)) for c in s[4:] + s[:4])) % 97 != 1:
        raise BadRequest(_t("Dit rekeningnummer (IBAN) klopt niet."))
    return s


def payment_ref(year: int, seq: int) -> str:
    """The structured message of Belgian banks: ten digits and the remainder by 97 as check (97 when it is 0)."""
    n = f"{year}{seq:06d}"
    c = n + f"{int(n) % 97 or 97:02d}"
    return f"+++{c[:3]}/{c[3:7]}/{c[7:]}+++"
