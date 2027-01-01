"""Workshop report as a real PDF (A4), written by a tiny pure-Python PDF writer (no dependency).

Standard Helvetica, WinAnsi (cp1252) so Dutch characters work. Text, rules, simple tables, automatic pagination.
Not tested on a real car: the report says so itself."""
from __future__ import annotations

import time
import unicodedata
from datetime import datetime
from typing import Any

from ..i18n import tr_text
from .report import NOT_TESTED_NL, mask_vin

PAGE_W, PAGE_H, MARGIN = 595.28, 841.89, 50.0

# Helvetica advance widths (1/1000 em) for chars 32..126
_W = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556, 556, 556, 556, 556, 556, 556, 556,
      278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667,
      611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833,
      556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]


# letters without a decomposition that names in Europe do use
_PLAIN = str.maketrans({"\u0142": "l", "\u0141": "L", "\u0111": "d", "\u0110": "D", "\u0131": "i", "\u2212": "-", "\u2011": "-"})


def _clean(s: Any) -> str:
    """Make text safe for WinAnsi: an unknown letter loses its accent, what then is still unknown becomes '?'. Control characters become spaces."""
    t = "" if s is None else tr_text(str(s)).translate(_PLAIN)
    out = []
    for ch in t:
        if ch in "\n\r\t":
            out.append(" ")
            continue
        try:
            ch.encode("cp1252")
            out.append(ch)
        except UnicodeEncodeError:
            out.append(unicodedata.normalize("NFKD", ch).encode("ascii", "ignore").decode() or "?")
    return "".join(out)


def text_width(s: str, size: float, bold: bool = False) -> float:
    w = 0
    for ch in s:
        o = ord(ch)
        w += _W[o - 32] if 32 <= o <= 126 else 556
    return w * size / 1000.0 * (1.06 if bold else 1.0)


def wrap(s: str, size: float, width: float, bold: bool = False) -> list[str]:
    lines: list[str] = []
    cur = ""
    for word in _clean(s).split(" "):
        while text_width(word, size, bold) > width and len(word) > 1:  # break overlong words (hex dumps, ids)
            k = len(word)
            while k > 1 and text_width(word[:k], size, bold) > width:
                k -= 1
            if cur:
                lines.append(cur)
                cur = ""
            lines.append(word[:k])
            word = word[k:]
        cand = (cur + " " + word) if cur else word
        if text_width(cand, size, bold) <= width or not cur:
            cur = cand
        else:
            lines.append(cur)
            cur = word
    lines.append(cur)
    return lines


def _esc(s: str) -> str:
    return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class PdfWriter:
    def __init__(self, title: str = "Rapport", footer: str = ""):
        self.title = _clean(title)
        self.footer = _clean(footer)
        self.pages: list[list[str]] = []
        self.y = 0.0
        self._new_page()

    # ---- layout ----
    def _new_page(self) -> None:
        self.pages.append([])
        self.y = PAGE_H - MARGIN

    def _ensure(self, h: float) -> None:
        if self.y - h < MARGIN + 18:
            self._new_page()

    def _put(self, x: float, y: float, s: str, size: float, bold: bool = False) -> None:
        self.pages[-1].append(f"BT /{'F2' if bold else 'F1'} {size:g} Tf {x:.2f} {y:.2f} Td ({_esc(s)}) Tj ET")

    def text(self, s: str, size: float = 10, bold: bool = False, gap: float = 2, indent: float = 0) -> None:
        lead = size * 1.3
        for ln in wrap(s, size, PAGE_W - 2 * MARGIN - indent, bold):
            self._ensure(lead)
            self.y -= lead
            self._put(MARGIN + indent, self.y, ln, size, bold)
        self.y -= gap

    def heading(self, s: str) -> None:
        self._ensure(40)  # keep heading with at least a line of content
        self.y -= 8
        self.text(s, 13, True, gap=2)
        self.rule()

    def rule(self) -> None:
        self.pages[-1].append(f"0.7 w 0.6 G {MARGIN:.2f} {self.y:.2f} m {PAGE_W - MARGIN:.2f} {self.y:.2f} l S 0 G")
        self.y -= 5

    def space(self, h: float = 6) -> None:
        self.y -= h

    def columns(self, blocks: list[tuple[str, list[str]]], size: float = 10) -> None:
        """Blocks of lines next to each other, each with a small heading (sender and receiver)."""
        width = (PAGE_W - 2 * MARGIN) / len(blocks)
        lead = size * 1.3
        cols = [[(ln, i == 0) for i, s in enumerate([head, *rows]) for ln in wrap(s, size, width - 12, i == 0)] for head, rows in blocks]
        height = max(len(c) for c in cols) * lead + 8
        self._ensure(height)
        for c, col in enumerate(cols):
            for i, (ln, bold) in enumerate(col, 1):
                self._put(MARGIN + c * width, self.y - i * lead, ln, size, bold)
        self.y -= height

    def table(self, header: list[str], rows: list[list[str]], widths: list[float], size: float = 9, align: str = "", bold_last: bool = False) -> None:
        """`align`: one letter per column, 'r' puts numbers under each other. `bold_last`: the last row is the total."""
        total = PAGE_W - 2 * MARGIN
        cw = [total * w / sum(widths) for w in widths]
        lead = size * 1.3

        def draw_row(cells: list[str], bold: bool) -> None:
            wrapped = [wrap(c, size, cw[i] - 6, bold) for i, c in enumerate(cells)]
            h = max(len(w) for w in wrapped) * lead + 6
            self._ensure(h)
            top = self.y
            x = MARGIN
            for i, lines in enumerate(wrapped):
                yy = top - 3
                for ln in lines:
                    yy -= lead
                    right = cw[i] - 6 - text_width(ln, size, bold) if align[i:i + 1] == "r" else 0
                    self._put(x + 3 + right, yy + 2.5, ln, size, bold)
                self.pages[-1].append(f"0.4 w 0.7 G {x:.2f} {top - h:.2f} {cw[i]:.2f} {h:.2f} re S 0 G")
                x += cw[i]
            self.y = top - h

        draw_row(header, True)
        for n, r in enumerate(rows, 1):
            if self.y - 30 < MARGIN + 18:
                self._new_page()
                draw_row(header, True)  # repeat header on a new page
            draw_row([str(c) for c in r], bold_last and n == len(rows))
        self.y -= 6

    # ---- output ----
    def to_bytes(self) -> bytes:
        n = len(self.pages)
        objs: list[bytes] = []  # 1 catalog, 2 pages, 3 F1, 4 F2, 5 info, then (page, content) pairs
        kids = " ".join(f"{6 + 2 * i} 0 R" for i in range(n))
        objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode())
        for nm in ("Helvetica", "Helvetica-Bold"):
            objs.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{nm} /Encoding /WinAnsiEncoding >>".encode())
        objs.append(f"<< /Title ({_esc(self.title)}) /Producer (AutoCAN) >>".encode("cp1252"))
        for i, ops in enumerate(self.pages):
            foot = f"{self.footer}  -  pagina {i + 1} van {n}".strip()
            body = list(ops)
            body.append(f"BT /F1 8 Tf {MARGIN:.2f} {MARGIN - 14:.2f} Td ({_esc(_clean(foot))}) Tj ET")
            stream = "\n".join(body).encode("cp1252")
            objs.append((f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] /Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
                         f"/Contents {7 + 2 * i} 0 R >>").encode())
            objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
        for o in offs:
            out += f"{o:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def extract_text(pdf: bytes) -> list[str]:
    """Return the text of each page (own content streams only; test helper)."""
    import re
    pages = []
    for m in re.finditer(rb"stream\n(.*?)\nendstream", pdf, re.S):
        s = m.group(1).decode("cp1252")
        parts = re.findall(r"\((?:\\.|[^\\)])*\) Tj", s)
        pages.append("\n".join(re.sub(r"\\(.)", r"\1", p[1:-4]) for p in parts))
    return pages


def page_count(pdf: bytes) -> int:
    import re
    m = re.search(rb"/Type /Pages /Kids \[[^\]]*\] /Count (\d+)", pdf)
    return int(m.group(1)) if m else 0


def _when(t: Any) -> str:
    return datetime.fromtimestamp(t).strftime("%d-%m-%Y %H:%M") if t else "nog niet afgesloten"


def render_report_pdf(rep: dict, *, vin: str | None = None, mask: bool = True, adapter: str | None = None,
                      coding_changes: list[dict] | None = None, odometer: dict | None = None, owner: str | None = None,
                      now: float | None = None) -> bytes:
    """Build the before/after report PDF from a finished (or open) WorkshopReport dict.

    vin: full VIN (only printed when mask=False); otherwise rep['vin_masked'] is used.
    coding_changes: [{module, name_nl, backup_id, t}]; odometer: {summary_nl, ok}."""
    if vin and not mask:
        vin_txt = vin.strip().upper()
    elif vin:
        vin_txt = mask_vin(vin)
    else:
        vin_txt = rep.get("vin_masked") or "onbekend"
    pdf = PdfWriter(f"Werkplaatsrapport {rep.get('label', '')}", footer="AutoCAN werkplaatsrapport")
    pdf.text(f"Werkplaatsrapport: {rep.get('label', '')}", 18, True, gap=4)
    pdf.text(f"Auto: {rep.get('car_nl') or 'onbekende auto'}", 10)
    pdf.text(f"Chassisnummer: {vin_txt}", 10)
    pdf.text(f"Adapter: {adapter or 'onbekend'}", 10)
    pdf.text(f"Gestart: {_when(rep.get('started'))}  -  afgesloten: {_when(rep.get('finished'))}", 10)
    pdf.text(f"Datum rapport: {_when(now if now is not None else time.time())}", 10)
    if owner:
        pdf.text(f"Eigenaar: {owner}", 10)

    before, after = rep.get("before"), rep.get("after")
    pdf.heading("Modules")
    names = {}
    for snap in (before, after):
        for m in (snap or {}).get("modules", []):
            names.setdefault(m.get("key"), m.get("name") or m.get("key"))

    def status(snap, key):
        if not snap:
            return "-"
        for m in snap["modules"]:
            if m.get("key") == key:
                n = len(m.get("dtcs") or [])
                return "geen foutcodes" if n == 0 else f"{n} foutcode(s)"
        return "niet gevonden"
    rows = [[str(nm), status(before, k), status(after, k)] for k, nm in names.items()]
    if rows:
        pdf.table(["Module", "Voor", "Na"], rows, [3, 2, 2])
    else:
        pdf.text("Geen modules in dit rapport.")

    d = rep.get("diff") or {"fixed": [], "new": [], "still": []}
    li = lambda xs: ", ".join(map(str, xs)) or "geen"  # noqa: E731
    pdf.heading("Foutcodes voor en na")
    pdf.text(f"Opgelost: {li(d['fixed'])}")
    pdf.text(f"Nieuw: {li(d['new'])}")
    pdf.text(f"Nog aanwezig: {li(d['still'])}")
    for label, snap in (("Voor", before), ("Na", after)):
        pdf.text(f"{label}" + (f" ({_when(snap.get('t'))}, accu " + (f"{snap['battery_v']:.1f} V" if snap.get("battery_v") is not None else "onbekend") + ")" if snap else ": nog niet afgesloten"), 11, True, gap=2)
        rws = []
        for m in (snap or {}).get("modules", []):
            for x in m.get("dtcs") or []:
                rws.append([str(m.get("name") or m.get("key")), str(x.get("code")), x.get("title_nl") or "uitleg onbekend"])
        if snap and not rws:
            pdf.text("Geen foutcodes.", indent=8)
        elif rws:
            pdf.table(["Module", "Code", "Uitleg"], rws, [3, 2, 6])

    pdf.heading("Uitgevoerde servicefuncties")
    acts = rep.get("actions") or []
    if acts:
        pdf.table(["Handeling", "Module", "Uitkomst", "Controles"],
                  [[a.get("recipe_name_nl") or "", a.get("module_name") or "", a.get("state") or "",
                    "; ".join(f"{x.get('text_nl')}: {x.get('result')}" for x in a.get("verify") or [])] for a in acts], [3, 2, 2, 4])
    else:
        pdf.text("Geen handelingen uitgevoerd.")

    if rep.get("findings"):
        pdf.heading("Stap voor stap uitgezocht")
        for f in rep["findings"]:
            pdf.text(str(f.get("title_nl") or ""), 11, True, gap=2)
            for x in f.get("trail") or []:
                vals = "; ".join(f"{v.get('label_nl')}: {v.get('text')}" for v in x.get("values") or [])
                pdf.text(f"{x.get('text_nl')} {x.get('answer_nl')}" + (f" ({vals})" if vals else ""), indent=8)
            pdf.text(f"Uitslag: {f.get('text_nl') or ''}", indent=8)
    if rep.get("adas"):
        pdf.heading("Rijhulp nagekeken")
        pdf.table(["Onderdeel", "Gedaan", "Nog open"], [[a["title_nl"], ", ".join(a["done"]) or "geen", ", ".join(a["open"]) or "geen"] for a in rep["adas"]], [2, 4, 4])
    if rep.get("car_values"):
        pdf.heading("Gegevens van deze auto")
        pdf.table(["Gegeven", "Waarde"], [[v["label_nl"], v["value"]] for v in rep["car_values"]], [2, 4])

    pdf.heading("Codeerwijzigingen")
    cc = coding_changes or []
    if cc:
        pdf.table(["Module", "Wijziging", "Back-up", "Tijd"],
                  [[c.get("module") or "", c.get("name_nl") or "", c.get("backup_id") or "geen", _when(c.get("t")) if c.get("t") else ""] for c in cc], [2, 4, 3, 2])
    else:
        pdf.text("Geen codeerwijzigingen.")

    pdf.heading("Kilometerstand-controle")
    if odometer:
        pdf.text(odometer.get("summary_nl") or "Geen samenvatting beschikbaar.")
    else:
        pdf.text("Niet beschikbaar voor dit rapport.")

    pdf.heading("Handtekening")
    pdf.text(NOT_TESTED_NL, 9)
    pdf.space(30)
    pdf.text("Datum: ____________________      Handtekening: ______________________________", 10)
    return pdf.to_bytes()
