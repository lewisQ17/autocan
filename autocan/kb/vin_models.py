"""Model of the car from the chassis number (VIN), only where a source backs it. Pure function, never raises.

Every rule says WHERE in the VIN it reads, WHICH source backs it, HOW SURE we are and which real VINs it was held against. The
result feeds the vehicle profile with source "chassisnummer"; a model the person picked always wins. Nothing here talks to the car.

Confidence per rule (same words as the rest of AutoCAN, nothing is "verified": nothing was tried on a real car):
- "likely"    a documentation source names the code (NHTSA vPIC, the Ross-Tech wiki which says in so many words that digits 7 and 8
              of the VIN hold the chassis code, Skoda's own article, a second documentation list) and, where a source we could
              find allowed, a real VIN from a sales listing agrees;
- "uncertain" only sales listings (many VINs whose listing names the model, no documentation) or one weak list.
Basis: "nhtsa" = official US data, "documentatie" = a written list of codes, "lijsten" = only seen in sales listings (not an official
source: the note says so).

A code that two models share (1K is a Golf V and a Jetta V; 5J a Fabia II and a Roomster) names NO model: the result lists
`candidates` and the person picks, because naming one would be a guess.

Checked on 2026-11-09 and dropped (could not be confirmed, so left out):
- BMW (positions 4-7 are a type key that only BMW's own tables, e.g. via RealOEM, turn into a model or engine; no public table found),
  Toyota/Lexus, Kia and the other Hyundai codes (only decoder sites, no documentation, no listing check), Renault/Dacia other than the
  Clio IV pattern (decoders contradict each other on where the model sits), Citroen, Mercedes codes other than 176/204/205/212/220
  (the position 4-6 rule is documented, but no real VIN was checked for them), Ford other than Fiesta/Focus III, Opel other than Astra J
  (a forum says position 4 is a platform letter, only P = Astra J has listings), Peugeot other than 208, Hyundai TMAD (i30 in
  every listing found, but nothing shows no other Hyundai shares it).
- VW group codes found in only one weak list and in no listing check: 3H Arteon, A1 T-Roc, C1 T-Cross, SK Caddy 4, 3G Passat B8,
  8W Audi A4, 5E Octavia III (the VINs carry NE, 5E is the type code), 3V Superb III, 5L Yeti, NF Citigo, 6H Fabia II (contradicts
  Ross-Tech's 5J), KL/5F Cupra and Leon IV, Skoda NA/NG/NH/NK Rapid.
- Engine or fuel from the VIN: Skoda's article shows ONE example (letter R in position 5 = 1.5 TSI 110 kW on an Octavia IV) and the Enyaq
  power ratings, no table; Mercedes' old engine letters apply to North America only; VW Europe fills positions 4-6 with ZZZ; the Opel
  engine letter comes from one decoder. Nothing was confirmed, so engine and fuel stay unknown (they come from what the car answers).
- NHTSA vPIC names a model for none of the European VINs checked (it only knows US-market codes; it even answers "505" for a Peugeot 208).

Alfa Romeo (checked 2026-11-09):
- NHTSA vPIC decoder (https://vpic.nhtsa.dot.gov/api/, official US government data) names the model for these patterns of
  positions 5-6 (position 4 is the restraint system, position 7 the drive/body code, so neither is matched here):
    `ZAR?AE`, `ZAR?AM`, `ZAR?AN` -> "Giulia (952)"      (e.g. ZARFAEBN5K7604796, ZARFANBN0L7625299, ZARFAMBNXR7684900)
    `ZAS?AJ`, `ZAS?AK`           -> "Stelvio"           (e.g. ZASFAJAN0K..., ZASPAKBN0K...)
    `ZAS?AT`                     -> "Tonale"            (e.g. ZASPATCW0R3054010)
    `ZARPAA[AB]`                 -> "4C" Coupe / Spider (ZARPAAAN0H... and ZARPAABN0K...)
  The NHTSA VIN code guides (vpic.nhtsa.dot.gov/mid, "Vehicle Identification Number Code Guide", Giulia MY2026, Stelvio MY2024,
  Tonale MY2024) show the same position 5-6 values (Giulia `AM`/`AN`, Stelvio `AJ`/`AK`, Tonale `AT`) and say that early
  production of Stelvio and Tonale carries WMI ZAR, later ZAS.
- Sales listings (weaker, not an official source) show these EU patterns, which vPIC does not know:
    `ZAR?AH` -> Stelvio (many 2.2 diesel Stelvio listings: ZARPAHLX1K7C49493, ZARFAHGU9J7B92048),
    `ZARNAS` -> Tonale (ZARNASAA6N3035997, ZARNASCA9N3061877),
    older Alfas have a type code in positions 4-6 and `000` in 7-9: `ZAR940000` Giulietta, `ZAR955000` MiTo, `ZAR960000` 4C
    (4C auction records ZAR9600000M...), and `ZAR932000` 156 (https://www.alfaworkshop.co.uk/find_alfa_romeo_chassis_number.shtml
    states 932 is the model code of the 156 and 000 is filler).
- NOT confirmed and therefore left out: a `952` or `949` in positions 4-6 (no Giulia or Stelvio VIN in the NHTSA data or in
  listings has it; the internal type codes 952 and 949 are not written into the VIN of these cars), `ZAR939` (both the 159
  and the Brera are type 939, so it names no single model), every other FCA make (Fiat/Lancia/Jeep/...: only forum and
  listing hints, some of them contradictory).

"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

_VIN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")

NHTSA = "nhtsa"
DOCS = "documentatie"
LISTINGS = "lijsten"
LIKELY = "likely"
UNCERTAIN = "uncertain"

_VPIC = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues/{}?format=json"
_GUIDE_GIULIA = "https://vpic.nhtsa.dot.gov/mid/home/displayfile/2147a395-cf52-4b1c-90f4-f3007edf5306"
_GUIDE_STELVIO = "https://vpic.nhtsa.dot.gov/mid/home/displayfile/f8a65342-eab2-4672-a96a-8985e5922f98"

_BASIS_NAME = {DOCS: "een lijst met typecodes", LISTINGS: "lijsten van verkochte auto's"}


@dataclass(frozen=True, slots=True)
class Rule:
    make: str
    model: str | None                 # None = the code is shared by several models: see `candidates`
    pattern: re.Pattern
    basis: str                        # NHTSA | DOCS | LISTINGS
    where_nl: str                     # which positions say it, in plain Dutch
    sources: tuple[str, ...]
    type_code: str | None = None
    confidence: str = LIKELY          # LIKELY | UNCERTAIN
    candidates: tuple[str, ...] = ()
    checked: tuple[str, ...] = ()     # real VINs (from listings or datacards) this rule was held against


def _r(make: str, model: str | None, rx: str, basis: str, where_nl: str, sources: tuple[str, ...], type_code: str | None = None,
       confidence: str | None = None, candidates: tuple[str, ...] = (), checked: tuple[str, ...] = ()) -> Rule:
    conf = confidence or (UNCERTAIN if basis == LISTINGS else LIKELY)
    return Rule(make, model, re.compile(rx), basis, where_nl, sources, type_code, conf, candidates, checked)


_ALFA: tuple[Rule, ...] = (
    _r("Alfa Romeo", "Giulia", r"^ZA[RS].A[EMN]", NHTSA, "tekens 5 en 6 (AE, AM of AN)",
       (_VPIC.format("ZARFAEBN5K7604796"), _VPIC.format("ZARFANBN0L7625299"), _GUIDE_GIULIA), "952"),
    _r("Alfa Romeo", "Stelvio", r"^ZA[RS].A[JK]", NHTSA, "tekens 5 en 6 (AJ of AK)",
       (_VPIC.format("ZASFAKAN0K7000001"), _GUIDE_STELVIO)),
    _r("Alfa Romeo", "Stelvio", r"^ZA[RS].AH", LISTINGS, "tekens 5 en 6 (AH), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/de/detail/zarpahlx1k7c49493-41pcqf/", "https://fastcarcheck.uk/vin-check/ZARFAHGU9J7B92048")),
    _r("Alfa Romeo", "Tonale", r"^ZA[RS].AT", NHTSA, "tekens 5 en 6 (AT)",
       (_VPIC.format("ZASPATCW0R3054010"),)),
    _r("Alfa Romeo", "Tonale", r"^ZARNAS", LISTINGS, "tekens 4 tot en met 6 (NAS), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/zarnasaa6n3035997-adudmf/",)),
    _r("Alfa Romeo", "4C", r"^ZARPAA[AB]", NHTSA, "tekens 4 tot en met 7 (PAAA of PAAB)",
       (_VPIC.format("ZARPAAAN0H7000001"), _VPIC.format("ZARPAABN0K7000001"))),
    _r("Alfa Romeo", "4C", r"^ZAR960000", LISTINGS, "tekens 4 tot en met 9 (960000), uit veilingnoteringen",
       ("https://www.classic.com/veh/2015-alfa-romeo-4c-coupe-zar9600000m184078-Wq8mkJn",), "960"),
    _r("Alfa Romeo", "Giulietta", r"^ZAR940000", LISTINGS, "tekens 4 tot en met 9 (940000), uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/zar94000007491865-driter/",), "940"),
    _r("Alfa Romeo", "MiTo", r"^ZAR955000", LISTINGS, "tekens 4 tot en met 9 (955000), uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/zar95500001032736-xbdizs/",), "955"),
    _r("Alfa Romeo", "156", r"^ZAR932000", LISTINGS, "tekens 4 tot en met 9 (932000)",
       ("https://www.alfaworkshop.co.uk/find_alfa_romeo_chassis_number.shtml",), "932"),
)



# --------------------------------------------------------------------------------------------------------------------------
# Volkswagen group: positions 7 and 8 hold the type code (Ross-Tech: "This chassis code can be found in VIN digits 7&8"). Positions
# 4-6 and 9 are filler (ZZZ) on European cars. The make comes from the first three characters (WVW, WVG, WV1, WV2 / WAU, WA1 / VSS /
# TMB); a code is only read together with its own make because the same two characters mean other models at other makes.
_ROSS = "https://wiki.ross-tech.com/wiki/index.php/Diagnostic_Procedures"
_CLUB = "https://clubvw.org.au/vwvin"
_SKODA_ART = "https://www.skoda-storyboard.com/en/skoda-world/innovation-and-technology/what-can-vin-codes-tell-you/"
_SKODA_LIST = "https://www.youcanic.com/wiki/skoda-vin-decoder"
_VW = r"^WV[WG12].{3}"
_AUDI = r"^WA[U1].{3}"
_SEAT = r"^VSS.{3}"
_SKODA = r"^TMB.{3}"


def _doc(make, model, wmi_rx, code, srcs, *, conf=LIKELY, cands=(), checked=(), basis=DOCS):
    pos = "tekens 7 en 8 (" + code + ")"
    return _r(make, model, wmi_rx + code, basis, pos, tuple(srcs), code, conf, tuple(cands), tuple(checked))


_VW_ROWS = (
    # (code, model | None, candidates, sources, confidence, checked VINs)
    ("AU", "Golf", (), (_ROSS, _CLUB), LIKELY, ("WVWZZZAUZFP590301",)),            # Golf VII, auto.ria listing
    ("CD", "Golf", (), (_CLUB, "https://carsbat.com/de/detail/wvwzzzcdznw131337-o9fdlo/"), LIKELY, ("WVWZZZCDZNW131337",)),
    ("1K", None, ("Golf", "Jetta"), (_ROSS, _CLUB), LIKELY, ("WVWZZZ1KZ8W081475",)),
    ("5K", None, ("Golf", "Jetta"), (_ROSS, _CLUB), LIKELY, ()),
    ("1J", None, ("Golf", "Bora", "Jetta"), (_ROSS, _CLUB), LIKELY, ()),
    ("5M", "Golf Plus", (), (_ROSS, _CLUB), LIKELY, ()),
    ("6R", "Polo", (), (_ROSS, _CLUB), LIKELY, ("WVWZZZ6RZCY045168",)),
    ("9N", "Polo", (), (_ROSS, _CLUB), LIKELY, ()),
    ("6N", "Polo", (), (_ROSS, _CLUB), LIKELY, ()),
    ("AW", "Polo", (), (_CLUB, "https://carsbat.com/en/detail/wvwzzzawzly025402-dthd3d/"), LIKELY, ("WVWZZZAWZLY025402",)),
    ("AA", "Up", (), (_CLUB, "https://carsbat.com/de/detail/wvwzzzaazgd096872-vhios2/"), LIKELY, ("WVWZZZAAZGD096872",)),
    ("6X", "Lupo", (), (_ROSS, _CLUB), LIKELY, ()),
    ("3B", "Passat", (), (_ROSS, _CLUB), LIKELY, ()),
    ("3C", "Passat", (), (_ROSS, _CLUB), LIKELY, ()),
    ("5N", "Tiguan", (), (_ROSS, _CLUB), LIKELY, ()),
    ("1T", "Touran", (), (_ROSS, _CLUB), LIKELY, ()),
    ("7L", "Touareg", (), (_ROSS, _CLUB), LIKELY, ()),
    ("7P", "Touareg", (), (_ROSS, _CLUB), LIKELY, ()),
    ("2K", "Caddy", (), (_ROSS, _CLUB), LIKELY, ()),
    ("1F", "Eos", (), (_ROSS, _CLUB), LIKELY, ()),
    ("13", "Scirocco", (), (_ROSS, _CLUB), LIKELY, ()),
    ("7M", "Sharan", (), (_ROSS, _CLUB), LIKELY, ()),
    ("7N", "Sharan", (), (_ROSS,), LIKELY, ()),
    ("7H", "Transporter", (), (_ROSS, _CLUB), LIKELY, ()),
    ("7J", "Transporter", (), (_ROSS, _CLUB), LIKELY, ()),
    ("2E", "Crafter", (), (_ROSS, _CLUB), LIKELY, ()),
    ("2H", "Amarok", (), (_ROSS, _CLUB), LIKELY, ()),
    ("9C", "New Beetle", (), (_ROSS, _CLUB), LIKELY, ()),
)

_AUDI_ROWS = (
    ("8X", "A1"), ("8Z", "A2"), ("8L", "A3"), ("8P", "A3"), ("8V", "A3"), ("8D", "A4"), ("8E", "A4"), ("8H", "A4"), ("8K", "A4"),
    ("8T", "A5"), ("8F", "A5"), ("4B", "A6"), ("4F", "A6"), ("4D", "A8"), ("4E", "A8"), ("4H", "A8"), ("8U", "Q3"), ("8R", "Q5"),
    ("4L", "Q7"), ("8N", "TT"), ("8J", "TT"), ("8S", "TT"),
)
_AUDI_CHECKED = {"8V": ("WAUZZZ8V7FA125191",)}

_SKODA_ROWS = (
    ("1Z", "Octavia", (_ROSS, _SKODA_LIST), LIKELY, ()),
    ("1U", "Octavia", (_ROSS, _SKODA_LIST), LIKELY, ()),
    ("NX", "Octavia", (_SKODA_ART,), LIKELY, ()),
    ("6Y", "Fabia", (_ROSS, _SKODA_LIST), LIKELY, ()),
    ("3T", "Superb", (_ROSS, _SKODA_LIST), LIKELY, ()),
    ("3U", "Superb", (_ROSS, _SKODA_LIST), LIKELY, ()),
)


def _vw_group() -> tuple[Rule, ...]:
    out: list[Rule] = []
    for code, model, cands, srcs, conf, chk in _VW_ROWS:
        out.append(_doc("Volkswagen", model, _VW, code, srcs, conf=conf, cands=cands, checked=chk))
    # Audi: Ross-Tech's list is the only documentation; it is a diagnostics vendor naming the VIN digits, so "likely"
    for code, model in _AUDI_ROWS:
        out.append(_doc("Audi", model, _AUDI, code, (_ROSS,), checked=_AUDI_CHECKED.get(code, ())))
    out.append(_doc("Audi", None, _AUDI, "4G", (_ROSS,), cands=("A6", "A7")))
    out.append(_doc("Audi", None, _AUDI, "4M", (_ROSS,), cands=("Q7", "Q8")))
    out.append(_doc("Audi", "Q3", _AUDI, "F3", (_ROSS,)))
    # SEAT
    out.append(_doc("SEAT", "Leon", _SEAT, "1P", (_ROSS,)))
    out.append(_doc("SEAT", None, _SEAT, "1M", (_ROSS,), cands=("Leon", "Toledo")))
    out.append(_doc("SEAT", "Ibiza", _SEAT, "6J", (_ROSS,)))
    out.append(_doc("SEAT", None, _SEAT, "6L", (_ROSS,), cands=("Ibiza", "Cordoba")))
    out.append(_doc("SEAT", None, _SEAT, "5P", (_ROSS,), cands=("Altea", "Toledo")))
    out.append(_doc("SEAT", "Leon", _SEAT, "5F", ("https://carsbat.com/en/detail/vsszzz5fzfr057315-jtr4af/",), conf=UNCERTAIN,
                    checked=("VSSZZZ5FZFR057315",), basis=LISTINGS))
    # Skoda
    for code, model, srcs, conf, chk in _SKODA_ROWS:
        out.append(_doc("Skoda", model, _SKODA, code, srcs, conf=conf, checked=chk))
    out.append(_doc("Skoda", None, _SKODA, "5J", (_ROSS,), cands=("Fabia", "Roomster")))
    out.append(_doc("Skoda", "Octavia", _SKODA, "NE", ("https://carsbat.com/en/detail/tmbjj7ne4k0171805-eos6cv/", _SKODA_LIST),
                    conf=UNCERTAIN, checked=("TMBJJ7NE4K0171805",), basis=LISTINGS))
    out.append(_doc("Skoda", "Fabia", _SKODA, "NJ", ("https://carsbat.com/en/detail/tmbjt6nj9hz021985-vbppk2/", _SKODA_LIST),
                    conf=UNCERTAIN, checked=("TMBJT6NJ9HZ021985", "TMBEM6NJXGZ180897"), basis=LISTINGS))
    return tuple(out)


# --------------------------------------------------------------------------------------------------------------------------
# Mercedes-Benz (European VINs): positions 4-6 are the series (Baureihe) as three digits: w220.wiki "characters 4, 5 and 6 identify
# the series, WDB2200671A419444 denotes a W220"; a DataMB datacard for WDD2043771G313071 reads chassis 204.377 (C 63 AMG). North
# American VINs use a letter in position 4 instead (en.wikibooks.org Mercedes-Benz VIN codes), so they do not match. Series -> model
# from the same wikibooks list (W204 C-Class, W205 C-Class, W212 E-Class, W220 S-Class).
_W220 = "https://w220.wiki/VIN_(Vehicle_Identification_Number)"
_WIKIBOOKS_MB = "https://en.wikibooks.org/wiki/Vehicle_Identification_Numbers_(VIN_codes)/Mercedes-Benz/VIN_Codes"
_MB = r"^WD[BD]"
_MERCEDES: tuple[Rule, ...] = (
    _r("Mercedes-Benz", "C-Class", _MB + "204", DOCS, "tekens 4 tot en met 6 (204)",
       (_W220, _WIKIBOOKS_MB, "https://mbworld.org/forums/attachments/c63-amg-w204/419480d1549116804-c63-vin-decode-wddgj7hbxeg313071.pdf"),
       "204", LIKELY, (), ("WDD2043771G313071",)),
    _r("Mercedes-Benz", "C-Class", _MB + "205", DOCS, "tekens 4 tot en met 6 (205)",
       (_W220, _WIKIBOOKS_MB, "https://carsbat.com/en/detail/wdd2050471f372287-ctr3li/"), "205", LIKELY, (), ("WDD2050471F372287",)),
    _r("Mercedes-Benz", "E-Class", _MB + "212", DOCS, "tekens 4 tot en met 6 (212)",
       (_W220, _WIKIBOOKS_MB, "https://carsbat.com/en/detail/wdd2120341a893238-mcx84s/"), "212", LIKELY, (), ("WDD2120341A893238",)),
    _r("Mercedes-Benz", "S-Class", _MB + "220", DOCS, "tekens 4 tot en met 6 (220)", (_W220, _WIKIBOOKS_MB), "220", LIKELY),
    _r("Mercedes-Benz", "A-Class", _MB + "176", LISTINGS, "tekens 4 tot en met 6 (176), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/wdd1760521j314014-iqxffk/",), "176", UNCERTAIN, (), ("WDD1760521J314014",)),
)

# --------------------------------------------------------------------------------------------------------------------------
# Other makes: ONLY patterns that many sales listings agree on (each listing names the model; no documentation was found).
_FORD_L = ("https://carsbat.com/en/detail/ford-fiesta-6144376255op/", "https://carsbat.com/en/detail/wf0dxxgakdeb04090-50covf/")
_LISTING_ONLY: tuple[Rule, ...] = (
    _r("Ford", "Fiesta", r"^WF0.{3}GAK", LISTINGS, "tekens 7 tot en met 9 (GAK), alleen bekend uit lijsten van verkochte auto's", _FORD_L,
       "GAK", checked=("WF0DXXGAKDER22966", "WF0DXXGAKDEB04090")),
    _r("Ford", "Focus", r"^WF0.{3}GCB", LISTINGS, "tekens 7 tot en met 9 (GCB), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/wf0lxxgcblct32844-memvrn/", "https://carsbat.com/en/detail/wf0lxxgcblce12291-mcedbl/"), "GCB",
       checked=("WF0LXXGCBLCT32844", "WF0LXXGCBLCE12291")),
    _r("Opel", "Astra", r"^W0LP", LISTINGS, "teken 4 (P), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/w0lpd6ejxcg108157-w1dstd/", "https://vxoc.org.uk/forum/printthread.php?tid=10"), "P",
       checked=("W0LPD6EJXCG108157",)),
    _r("Renault", "Clio", r"^VF15R", LISTINGS, "tekens 4 en 5 (5R), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/vf15r4m0e48519043-cc7lse/",), "5R", checked=("VF15R4M0E48519043",)),
    _r("Peugeot", "208", r"^VF3C[AC]", LISTINGS, "tekens 4 en 5 (CA of CC), alleen bekend uit lijsten van verkochte auto's",
       ("https://carsbat.com/en/detail/vf3cc8hr0ft039336-ehjflf/", "https://carsbat.com/en/detail/vf3cahnz6ft119853-tzhdmm/"), None,
       checked=("VF3CC8HR0FT039336", "VF3CAHNZ6FT119853")),
)

RULES: tuple[Rule, ...] = _ALFA + _vw_group() + _MERCEDES + _LISTING_ONLY


def normalize_vin(vin: object) -> str:
    return re.sub(r"[\s\-]", "", vin).upper() if isinstance(vin, str) else ""


def _note(rule: Rule) -> str:
    if rule.candidates:
        names = " of ".join(rule.candidates) if len(rule.candidates) == 2 else ", ".join(rule.candidates[:-1]) + " of " + rule.candidates[-1]
        return (f"Dit chassisnummer ({rule.where_nl}) hoort bij een {names}. Welke het is, kan AutoCAN er niet uit afleiden: "
                "kies je model zelf.")
    if rule.basis == NHTSA:
        return (f"Het model ({rule.model}) is afgeleid uit {rule.where_nl} van het chassisnummer, volgens de gegevens van "
                "de Amerikaanse overheid (NHTSA).")
    if rule.basis == DOCS:
        return (f"Het model ({rule.model}) is afgeleid uit {rule.where_nl} van het chassisnummer, volgens een gepubliceerde lijst "
                "met typecodes. Dat is geen opgave van de fabrikant, dus controleer of het klopt.")
    return (f"Het model ({rule.model}) is afgeleid uit {rule.where_nl}. Dat is geen officiële bron, dus controleer "
            "of het klopt.")


def model_from_vin(vin: object) -> dict | None:
    """`{make, model, type_code, source: "chassisnummer", basis: "nhtsa"|"documentatie"|"lijsten", confidence: "likely"|"uncertain",
    candidates: [..], checked: [vins], where_nl, note_nl, sources}` or None. `model` is None (and `candidates` filled) when the code
    is shared by several models: the person has to pick."""
    v = normalize_vin(vin)
    if not _VIN.match(v):
        return None
    for rule in RULES:
        if rule.pattern.match(v):
            return {"make": rule.make, "model": rule.model, "type_code": rule.type_code, "source": "chassisnummer",
                    "basis": rule.basis, "confidence": rule.confidence, "candidates": list(rule.candidates),
                    "checked": list(rule.checked), "where_nl": rule.where_nl, "note_nl": _note(rule), "sources": list(rule.sources)}
    return None


def same_make(a: object, b: object) -> bool:
    """Loose make comparison ("Alfa Romeo" == "alfa-romeo" == "alfa_romeo" == "Škoda" == "Skoda")."""
    def f(x: object) -> str:
        t = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().lower()
        return re.sub(r"[^a-z0-9]", "", t)
    return bool(f(a)) and f(a) == f(b)
