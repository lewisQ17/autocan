"""Giulia proxi coding catalog. Source: the owner's project notes (not public; docs/V2.md).

Facts that are NOT known and are therefore never hardcoded: the DID/block that holds the proxi on this car, and whether
the byte numbers in the notes count from 0 or 1. `score_block` collects evidence for both; it never states them as fact.
Nothing here has been tried on a real car.
"""
from __future__ import annotations

from dataclasses import dataclass, field

HIGHEST_BYTE = 202           # the highest byte the block must contain; a 2024 car is said to have more (217)
RACE_VALUES = {0xAC: "fabriek", 0xCC: "race met weergave", 0xEC: "race zonder weergave"}
# Byte 88 was read as B4 on a Stelvio 6d-temp in the notes: not every car starts at AC.
OTHER_SEEN_BYTE_88 = {0xB4: "gezien op een Stelvio 6d-temp", 0xD4: "twee bronnen noemen dit de race-stand van een auto die af fabriek op B4 staat"}
FORBIDDEN_BYTES = {66: "Byte 66 (Race op infotainment) blijft met rust: de uitlijning faalt dan en de kilometerteller knippert.",
                   217: "Byte 217 (piep bij verkeersborden) blijft met rust: bij de eigenaar die hem wijzigde kon de camera zich niet meer kalibreren."}

AFTER_STEPS = [
    "Na elke wijziging moeten de andere modules dezelfde instellingen krijgen (proxi-uitlijning). Dat doet AutoCAN bij "
    "Functies › Andere modules afstemmen.",
    "Zet na het afstemmen het contact uit, doe de auto op slot en wacht vijf minuten. Knipperende kilometers verdwenen zo bij andere eigenaars.",
    "Lees daarna met AutoCAN de foutcodes van de remmodule. Staat er geen code over kalibreren, dan hoef je waarschijnlijk niets te doen.",
    "Staat er wel zo'n code, gebruik dan de recepten om te kalibreren: stuurhoek, versnellingssensoren en druksensor van de rem. Camera en radar "
    "alleen als de auto daar een melding over geeft.",
    "Kent AutoCAN het nummer nog niet? Laat een garage het één keer doen terwijl AutoCAN meeluistert. Lukt dat, dan kan AutoCAN het daarna zelf.",
    "Rijd niet met rijhulp tot de kalibraties klaar zijn.",
    "Blijft de auto klagen over de RF-hub (sleutels)? AutoCAN schrijft nooit in die module. Lees de foutcodes en noteer ze. Een garage kan die "
    "module bijwerken.",
    "Lees daarna alle foutcodes uit en wis ze pas als je begrijpt waar ze vandaan komen.",
]

# v6 service recipes (autocan/service/recipes/fca_giorgio_service.json) that follow a proxi change, in this order. The alignment itself is functions/align.py.
AFTER_RECIPES = ["giorgio_eps_stuurhoek_kalibreren", "giorgio_abs_versnellingssensoren_kalibreren", "giorgio_abs_druksensor_kalibreren",
                 "giorgio_camera_kalibratie_statisch", "giorgio_radar_uitlijnen"]


@dataclass(frozen=True)
class CodingFunction:
    key: str
    byte: int
    name_nl: str
    effect_nl: str
    risk: str                                   # "middel" | "hoog"
    mask: int | None = None                     # bits set with |=
    values: dict[int, str] = field(default_factory=dict)    # whole-byte values
    prerequisites_nl: tuple[str, ...] = ()
    notes_nl: tuple[str, ...] = ()
    plannable: bool = True
    refusal_nl: str | None = None

    def to_json(self) -> dict:
        return {"key": self.key, "byte": self.byte, "name": self.name_nl, "effect": self.effect_nl, "risk": self.risk,
                "mask": f"{self.mask:02x}" if self.mask is not None else None,
                "values": {f"{k:02x}": v for k, v in self.values.items()},
                "prerequisites": list(self.prerequisites_nl), "notes": list(self.notes_nl),
                "plannable": self.plannable, "refusal": self.refusal_nl}


CATALOG: tuple[CodingFunction, ...] = (
    CodingFunction("filepiloot", 166, "Filepiloot, snelwegpiloot en intelligente snelheid",
                   "Zet filepiloot, snelwegpiloot en intelligente snelheid aan (|= 0x8C).", "middel", mask=0x8C,
                   notes_nl=("Bits 4-5 moeten op stand 2 blijven staan.", "Bit 6 is de dodehoekbewaking: niet aanraken.")),
    CodingFunction("verkeersborden", 159, "Verkeersborden: menu en afwijkingsdrempel",
                   "Toont het menu voor verkeersborden en de afwijkingsdrempel (|= 0xC0).", "middel", mask=0xC0),
    CodingFunction("hand_op_stuur", 167, "Hand-op-stuur-sensor",
                   "Zet de hand-op-stuur-sensor aan (|= 0x08).", "middel", mask=0x08,
                   prerequisites_nl=("Controleer eerst of de hardware er is: bit 3 van byte 167.",)),
    CodingFunction("menu_intelligente_snelheid", 177, "Menu intelligente snelheid",
                   "Toont het menu voor intelligente snelheid (|= 0x40).", "middel", mask=0x40),
    CodingFunction("menu_bordafwijking", 202, "Menu bordafwijking",
                   "Toont het menu voor de bordafwijking (|= 0x01).", "middel", mask=0x01),
    CodingFunction("race_stand", 88, "Race-stand",
                   "CC = race met weergave, EC = race zonder weergave, AC = fabriek.", "middel", values=dict(RACE_VALUES),
                   prerequisites_nl=("Lees eerst je eigen waarde uit: niet elke auto staat op AC.",),
                   notes_nl=("Bijwerking: het gaspedaal volgt altijd de N-map.", "Byte 66 nooit aanraken.")),
    CodingFunction("afstandsstart", 108, "Afstandsstart",
                   "Zou afstandsstart activeren (|= 0x01).", "hoog", mask=0x01,
                   prerequisites_nl=("Vraagt sleutelprocedures die AutoCAN niet kan uitvoeren.",),
                   notes_nl=("Volgens de notities niet voor dit modeljaar: twee eigenaars konden daarna niet meer starten.",
                             "Euro 6D-diesel is uitgesloten."),
                   plannable=False,
                   refusal_nl="Afstandsstart voert AutoCAN niet uit: het hoge risico (twee eigenaars konden niet meer starten) "
                              "en de nodige sleutelprocedures vallen buiten wat AutoCAN veilig kan doen."),
)
BY_BYTE: dict[int, CodingFunction] = {f.byte: f for f in CATALOG}


def function_state(fn: CodingFunction, value: int | None) -> str:
    """"aan" | "uit" | "deels" for mask functions; the value's name for value functions; "onbekend" when not known."""
    if value is None:
        return "onbekend"
    if fn.mask is not None:
        hit = value & fn.mask
        return "aan" if hit == fn.mask else ("uit" if hit == 0 else "deels")
    return fn.values.get(value, "onbekend")


def infer_index_base(block: bytes) -> int | None:
    """0 or 1 when byte 88 holds a known race value under exactly one numbering, else None (never a guess)."""
    hits = [base for base in (0, 1) if 88 - base < len(block) and block[88 - base] in RACE_VALUES]
    return hits[0] if len(hits) == 1 else None


def score_block(block: bytes) -> dict:
    """Evidence that a block could be the proxi. `zeker` is always False: content can only ever suggest it."""
    evidence: list[str] = []
    score = 0
    base = infer_index_base(block)
    # byte N sits at index N - base: counting from 0 needs one byte more than counting from 1
    needed = HIGHEST_BYTE + (1 if base == 0 else 0)
    long_enough = len(block) >= needed
    if long_enough:
        score += 1
        evidence.append(f"Lang genoeg ({len(block)} bytes) voor byte {HIGHEST_BYTE}.")
    else:
        evidence.append(f"Te kort ({len(block)} bytes) om byte {HIGHEST_BYTE} te bevatten"
                        + (" als je vanaf 0 telt." if base == 0 else "."))
    if base is not None:
        score += 2
        evidence.append(f"Byte 88 heeft waarde {block[88 - base]:02X} als je telt vanaf {base}: een bekende race-stand.")
    else:
        for b in (0, 1):
            if 88 - b < len(block) and block[88 - b] in OTHER_SEEN_BYTE_88:
                evidence.append(f"Byte 88 (tellend vanaf {b}) is {block[88 - b]:02X}: {OTHER_SEEN_BYTE_88[block[88 - b]]}.")
    if base is not None and 166 - base < len(block) and (block[166 - base] >> 4) & 0x03 == 2:
        score += 1
        evidence.append("Bits 4-5 van byte 166 staan op stand 2, zoals de notities beschrijven.")
    if block:
        printable = sum(1 for c in block if 0x20 <= c < 0x7F)
        if printable / len(block) > 0.8:
            score -= 2
            evidence.append("Het blok bestaat vooral uit leesbare tekst, wat niet past bij configuratiebytes.")
        if len(set(block)) <= 2:
            score -= 2
            evidence.append("Het blok is bijna leeg (slechts één of twee verschillende waarden).")
    return {"score": score, "length_ok": long_enough, "index_base": base, "evidence": evidence, "zeker": False}
