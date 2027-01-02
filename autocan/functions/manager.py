"""FunctionsManager: "what can my car do, and is it on?" Lists recipes for this car, reads their state from a proxi block,
gives a read-only byte view and turns a wish into either an AutoCAN coding plan or exact instructions for the right tool.

Collaborators are injected so this runs without a car and without the HTTP layer:
    profile()       -> dict | None   {make, model, year, engine, ...} (the vehicle profile; sync callable)
    block_source()  -> dict | None   {data: bytes | hex: str, ecu, did} the last block AutoCAN read itself
    coding          -> object with `async plan(ecu_key, did, changes, index_base)` (session.coding.CodingManager)
    pack_items()    -> list[dict]    recipes from user car packs; each is validated like a bundled one, bad ones dropped
Keyword-only, for writing recipes ourselves (apply_mode autocan_bits): vin(), settings (.get), signals(key, max_age), sgw(), refresh()
(async, one read-only look at speed, voltage and rpm), guard, finder, ecus(). Without them a recipe simply stays via_tool.

Honest limits, repeated in what the UI shows: nothing here has been tried on a real car; the proxi byte numbers in the
sources have an unknown base (0 or 1); a state is only stated when the bytes AND the base are known; unknown stays unknown.
Safety-relevant items (belt chime, ADAS, ESC, legal lighting, video while driving) need `human=True` and an extra explicit
`safety_confirm`: an agent never gets steps or a plan for them. `human` defaults to False (fail closed).
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Callable

from ..core.model import Blocked
from ..i18n import t as _t
from ..kb import coding_giulia as giulia_cat
from ..session.errors import BadRequest, NotFound
from .align import AlignManager
from . import finder as finder_mod
from . import proxi as px
from . import recipes as rc

log = logging.getLogger("autocan.functions")

DISCLAIMER_NL = ("Niets hiervan is door AutoCAN op een echte auto uitgeprobeerd. De recepten komen uit fora, handleidingen en "
                 "de sites van tools; bij elk recept staat de bron en hoe zeker die is. Wat onbekend is, blijft onbekend.")
AGENT_REFUSAL_NL = ("Dit is een veiligheidsrelevante functie. Alleen een mens kan die vanuit de AutoCAN-app zelf bevestigen: "
                    "een agent krijgt hier geen stappen of plan voor.")
SAFETY_CONFIRM_NL = ("Dit raakt de veiligheid. Bevestig uitdrukkelijk dat je begrijpt wat je wijzigt (safety_confirm: true).")
INDEX_BASE_WARNING_NL = ("Let op: de bytenummers in de bronnen tellen mogelijk vanaf 0 of vanaf 1. Geen enkele bron zegt het "
                         "met zekerheid. Controleer het op je eigen uitlezing voor je iets wijzigt.")
CANNOT_NL = "AutoCAN kan dit nog niet."
LEARN_NL = ("Zo kan het leren: laat een garage het één keer doen terwijl AutoCAN meeluistert (Meekijken en leren). Of vergelijk twee uitlezingen: "
            "een van vóór en een van na de wijziging.")
PROXI_STEPS_NL = (
    "Lees eerst de volledige proxi uit met AutoCAN (Zoek mijn instellingen) en bewaar die als back-up.",
    "Zorg voor een stabiele spanning van de accu (lader aan) en wijzig één byte tegelijk.",
    "Stem na de wijziging de andere modules af (Functies › Andere modules afstemmen). Tijdens het afstemmen kan de auto volgens een forumpost "
    "tijdelijk niet in versnelling gezet worden: doe dit op een veilige plek.",
)
RANK = {"dit_model": 0, "merk_algemeen": 1, "model_onbekend": 2, "ander_model": 3}

ENGINE_RUNNING_RPM = 50
SHORTEST_BLOCK = 160               # shortest settings block of a Giulia or Stelvio that owners showed (163 bytes, perhaps not complete)
SGW_BLOCKS = ("aanwezig", "waarschijnlijk")
SGW_NEEDS_NL = ("Een garage met een toestel dat zich online bij de fabrikant aanmeldt. AutoCAN kan zich niet aanmelden.",
                "Weet je zeker dat jouw auto geen Security Gateway heeft? Leg dat dan vast bij Instellingen > Security Gateway.")
SGW_REFUSAL_NL = ("Deze auto heeft waarschijnlijk een Security Gateway. Die houdt schrijven tegen, dus AutoCAN begint er niet aan. "
                  "Wijzigen kan dan alleen na aanmelding bij de fabrikant, zoals een garage dat doet.")
ENGINE_REFUSAL_NL = "Zet eerst de motor uit (contact aan laten). AutoCAN schrijft niet terwijl de motor draait."
NO_BLOCK_NL = ("AutoCAN weet nog niet in welk blok je instellingen staan. Tik op 'Zoek mijn instellingen' en bevestig het gevonden blok: "
               "zolang een mens dat niet deed, schrijft AutoCAN niets.")
BASE_UNPROVEN_NL = ("De bytenummers kunnen vanaf 0 of vanaf 1 tellen, en dat is voor dit blok niet bewezen: de tekst OUTPUT-SIT staat er niet "
                    "op een vaste plek in. Kies zelf de nummering als je die zeker weet (Zoek mijn instellingen > Bevestigen).")
HUMAN_ONLY_NL = "Alleen een mens kan dit blok bevestigen, in de AutoCAN-app zelf. Een agent kan dat niet."


def _block_bytes(src: Any) -> bytes | None:
    if not isinstance(src, dict):
        return None
    data = src.get("data")
    if isinstance(data, (bytes, bytearray)):
        return bytes(data)
    h = src.get("hex")
    if isinstance(h, str):
        try:
            return bytes.fromhex(h)
        except ValueError:
            return None
    return None


class FunctionsManager:
    def __init__(self, profile: Callable[[], dict | None] | None = None,
                 block_source: Callable[[], dict | None] | None = None, coding: Any = None,
                 pack_items: Callable[[], list] | None = None, recipes_dir=None, clock: Callable[[], float] = time.time,
                 *, vin: Callable[[], str | None] | None = None, settings: Any = None,
                 signals: Callable[[str, float], Any] | None = None, sgw: Callable[[], dict] | None = None,
                 refresh: Callable[[], Any] | None = None, guard: Any = None, finder: Any = None,
                 ecus: Callable[[], list] | None = None, battery: Callable[[], float | None] | None = None, learn: Any = None):
        self.learn = learn                              # LearnStore (learned recipes), optional
        self._profile = profile
        self._block_source = block_source
        self._coding = coding
        self._pack_items = pack_items
        self._clock = clock
        self._dir = recipes_dir
        self._dump: dict | None = None
        self._vin = vin
        self._settings = settings
        self._signals = signals
        self._sgw = sgw
        self._refresh = refresh
        self._guard = guard
        self._finder = finder
        self._ecus = ecus
        self._battery = battery
        self._scan: dict | None = None                  # last result of "Zoek mijn instellingen"
        self._found: dict | None = None                 # the confident candidate, read in full; a guess until confirmed
        self._align: AlignManager | None = None          # made by aligner(), needs the adapter's cable state
        self._confirmed: dict | None = None             # what a human confirmed; only this may be written to
        loaded = rc.load_all(recipes_dir)
        self._groups: list[dict] = loaded["groups"]
        self._items: dict[str, dict] = loaded["items"]
        self.load_errors: list[str] = loaded["errors"]
        self._hints: dict[int, list[dict]] = {}
        for g in self._groups:
            for h in g["byte_hints"]:
                self._hints.setdefault(h["byte"], []).append(h)
        self._readings: dict[int, list[dict]] = {}
        for g in self._groups:
            for r in g["byte_readings"]:
                self._readings.setdefault(r["byte"], []).append(r)
        self._group_info = {g["group"]: g for g in self._groups}
        self._register_bits()

    # ---- recipe writer wiring ---------------------------------------------------------------------
    def _register_bits(self) -> None:
        reg = getattr(self._coding, "register_bit_fields", None)
        if not callable(reg):
            return
        fields: dict[int, dict] = {}
        for it in self._items.values():
            if it["apply_mode"] != "autocan_bits":
                continue
            f = it["fields"][0]
            if f["byte"] in fields:
                self.load_errors.append(f"{it['id']}: byte {f['byte']} wordt al door een ander recept gebruikt en is overgeslagen.")
                continue
            fields[f["byte"]] = {"mask": f["mask"], "targets": [f["on"][0], f["off"][0]], "name": it["name_nl"], "risk": it["risk"],
                                 "safety_relevant": it["safety_relevant"], "item_id": it["id"]}
        reg(fields)
        auth = getattr(self._coding, "register_block_authority", None)
        if callable(auth):
            auth(self._confirmed_identity)
        listen = getattr(self._coding, "add_block_listener", None)
        if callable(listen):
            listen(self._on_block_written)

    @property
    def _bits_writer(self) -> bool:
        return (self._guard is not None and callable(getattr(self._coding, "plan_bits", None)))

    # ---- car ---------------------------------------------------------------------------------------
    def car(self, make: Any = None, model: Any = None, year: Any = None) -> dict:
        """The car the list is for: the manual override when given, else the vehicle profile, else unknown."""
        if make:
            src, prof = "handmatig", {"make": make, "model": model, "year": year}
        else:
            src, prof = "profiel", None
            if self._profile is not None:
                try:
                    prof = self._profile()
                except Exception:  # noqa: BLE001 - a broken profile must never break the list
                    log.exception("voertuigprofiel kon niet gelezen worden")
        prof = prof if isinstance(prof, dict) else {}
        label = prof.get("make")
        makes = rc.normalize_makes(label)
        if not makes:
            src = "onbekend"
        return {"make": label or None, "makes": makes, "model": prof.get("model") or None, "year": prof.get("year") or None,
                "engine": prof.get("engine") or None, "source": src, "known": bool(makes)}

    def _all_items(self) -> dict[str, dict]:
        items = dict(self._items)
        if self._pack_items is not None:
            try:
                extra = self._pack_items() or []
            except Exception:  # noqa: BLE001
                log.exception("recepten uit autopakketten konden niet gelezen worden")
                extra = []
            for raw in extra:
                try:
                    it = rc.normalize_item(raw, "autopakket")
                except rc.RecipeError as e:
                    log.warning("recept uit autopakket genegeerd: %s", e)
                    continue
                if it["id"] not in items:
                    it["group"] = "pakket"
                    self._safety_from_catalog(it, items)
                    if it["apply_mode"] == "autocan_bits":           # a car pack can never add bytes AutoCAN writes
                        it["apply_mode"] = "tool"
                        it["why_not_autocan_nl"] = "AutoCAN schrijft recepten uit autopakketten nooit zelf."
                    items[it["id"]] = it
        return items

    @staticmethod
    def _safety_from_catalog(it: dict, bundled: dict[str, dict]) -> None:
        """A car pack cannot declare a catalog byte harmless: whoever knows the byte (AutoCAN's own catalog) decides.
        The safety flag of a pack item that writes a catalog function is at least the one of the bundled recipe."""
        key = it.get("autocan_key")
        if not key:
            return
        ref = bundled.get(f"alfa_{key}")
        if ref is None or not any(c.key == key for c in giulia_cat.CATALOG):
            it["safety_relevant"] = True                      # unknown byte function: fail closed
            return
        it["safety_relevant"] = bool(it["safety_relevant"] or ref["safety_relevant"])

    @staticmethod
    def _applies(item: dict, car: dict) -> str | None:
        """None = the recipe is for another make."""
        if not set(item["makes"]) & set(car["makes"]):
            return None
        return rc.model_level(item["models"], car["model"])

    # ---- block / state -------------------------------------------------------------------------------
    def _context(self) -> dict | None:
        """The block states are read from: the block a human confirmed, a pasted dump, the found candidate, or the last read block."""
        conf = self._live_confirmed()
        if conf is not None:
            return {"data": conf["block"], "source": "bevestigd_blok",
                    "base": px.resolve_index_base(conf["block"], conf["base"]),
                    "label": f"uit het blok dat jij bevestigde (module {conf['ecu_name'] or conf['ecu']})"}
        if self._dump is not None:
            d = self._dump
            return {"data": d["data"], "source": "proxi_dump", "base": px.resolve_index_base(d["data"], d["user_base"]),
                    "label": "uit de geplakte proxi-uitlezing"}
        found = self._live_found()
        if found is not None:
            return {"data": found["block"], "source": "gevonden_blok", "base": px.resolve_index_base(found["block"]),
                    "label": "uit het blok dat AutoCAN vond op je carrosseriecomputer (nog niet door jou bevestigd)"}
        src = None
        if self._block_source is not None:
            try:
                src = self._block_source()
            except Exception:  # noqa: BLE001
                log.exception("gelezen blok kon niet opgehaald worden")
        data = _block_bytes(src)
        if not data:
            return None
        return {"data": data, "source": "uitgelezen_blok", "base": px.resolve_index_base(data, None),
                "label": "uit het blok dat AutoCAN las (of dit echt de proxi is, is niet zeker)"}

    @staticmethod
    def _eval_field(f: dict, data: bytes, base: int) -> tuple[str, str | None, str | None]:
        """(state, reading, current_hex). Raises IndexError when the byte is outside the block."""
        idx = f["byte"] - base
        if not 0 <= idx < len(data):
            raise IndexError
        v = data[idx]
        masked = v & f["mask"]
        reading = f["values"].get(masked)
        if masked in f["on"]:
            st = "aan"
        elif masked in f["off"]:
            st = "uit"
        else:
            on0 = f["on"][0] if f["on"] else 0
            # several bits, some of them set: neither fully on nor off
            st = "deels" if on0 and masked and masked & ~on0 == 0 else "onbekend"
        return st, reading, f"{v:02x}"

    def _evaluate(self, item: dict, ctx: dict | None, applies: str) -> dict:
        res = {"state": "onbekend", "state_detail_nl": None, "reading_nl": None, "current": [], "how_known": "niet uitgelezen",
               "state_by_base": None}
        if not item["fields"]:
            res["how_known"] = "staat niet in een proxi-blok dat AutoCAN kan lezen"
            return res
        if applies == "ander_model":
            res["how_known"] = "gemeld voor een ander model: niet beoordeeld"
            return res
        if applies == "model_onbekend":
            res["how_known"] = "je model is onbekend: niet beoordeeld"
            return res
        if ctx is None:
            res["how_known"] = "nog niet uitgelezen: plak een proxi-uitlezing of lees het blok"
            return res
        data, base = ctx["data"], ctx["base"]["base"]
        bases = [base] if base is not None else [0, 1]
        outcomes = []
        for b in bases:
            try:
                parts = [self._eval_field(f, data, b) for f in item["fields"]]
            except IndexError:
                outcomes.append(None)
                continue
            states = [p[0] for p in parts]
            if all(s == "aan" for s in states):
                st = "aan"
            elif all(s == "uit" for s in states):
                st = "uit"
            else:
                st = "onbekend"
            reading = "; ".join(p[1] for p in parts if p[1]) or None
            outcomes.append({"state": st, "reading": reading, "current": [{"byte": f["byte"], "value": p[2]} for f, p in zip(item["fields"], parts)],
                             "mixed": ("aan" in states and "uit" in states) or "deels" in states})
        if any(o is None for o in outcomes):
            res["how_known"] = f"een byte ligt buiten het blok ({len(data)} bytes)"
            res["state_detail_nl"] = "Het blok is te kort voor dit item, of de nummering klopt niet."
            return res
        if base is None:
            res["state_by_base"] = {str(b): o["state"] for b, o in zip(bases, outcomes)}
            if outcomes[0]["state"] == outcomes[1]["state"] and outcomes[0]["reading"] == outcomes[1]["reading"]:
                o = outcomes[0]
                res["how_known"] = ctx["label"] + " (met beide nummeringen hetzelfde resultaat)"
            else:
                res["how_known"] = "de nummering (vanaf 0 of 1) is niet te bepalen: het resultaat hangt ervan af"
                res["state_detail_nl"] = "Vanaf 0 geteld: %s. Vanaf 1 geteld: %s." % (outcomes[0]["state"], outcomes[1]["state"])
                return res
        else:
            o = outcomes[0]
            res["how_known"] = ctx["label"] + f"; bytenummers vanaf {base}"
        res["current"] = o["current"]
        res["reading_nl"] = o["reading"]
        if item["reading_only"]:
            res["state"] = "onbekend"
            res["state_detail_nl"] = "Dit is een waarde om te lezen, geen aan/uit-schakelaar."
        else:
            res["state"] = o["state"]
            if o["state"] == "onbekend":
                res["state_detail_nl"] = ("Een deel van de bits staat anders dan de bron beschrijft." if o["mixed"]
                                          else "De byte heeft een waarde die de bron niet beschrijft.")
        return res

    # ---- listing ---------------------------------------------------------------------------------------
    def _steps(self, item: dict, human: bool) -> list[str]:
        if item["safety_relevant"] and not human:
            return []
        steps = list(item["steps_nl"])
        if item["fields"] and item["apply_mode"] != "none" and item["requires_alignment"] is not False:
            steps = [*steps, *PROXI_STEPS_NL]
        return steps

    @staticmethod
    def _can_apply(item: dict, applies: str, has_writer: bool, bits_writer: bool = False) -> str:
        if item["apply_mode"] == "none" or applies == "ander_model":
            return "nee"
        if applies == "dit_model" and has_writer and (item["apply_mode"] == "autocan_catalog"
                                                       or (item["apply_mode"] == "autocan_bits" and bits_writer)):
            return "ja"
        return "via_tool"

    def _needs(self, item: dict) -> list[str]:
        needs = [item["tool"], item["hardware_needed"]]
        group = self._group_info.get(item.get("group") or "")
        if group and group.get("hardware_nl"):
            needs.append(group["hardware_nl"])
        return [n for n in needs if n]

    def _sgw_effective(self) -> str | None:
        if self._sgw is None:
            return None
        try:
            return (self._sgw() or {}).get("effective")
        except Exception:  # noqa: BLE001
            log.exception("SGW-status kon niet gelezen worden")
            return None

    def _apply_info(self, item: dict, applies: str) -> dict:
        """Per function: can AutoCAN do it right now, and if not: exactly why and what is needed."""
        needs = self._needs(item)
        mode = item["apply_mode"]
        if mode == "none" or applies == "ander_model":
            why = item.get("refusal_nl") or ("Dit recept is gemeld voor een ander model." if applies == "ander_model"
                                              else "AutoCAN voert dit niet uit en kent er geen bevestigde werkwijze voor.")
            return {"button": False, "stage": "nee", "why_not_nl": why, "needs_nl": needs}
        if mode == "autocan_catalog":
            conf = self._live_confirmed()          # then plan() already knows the module and the place: nothing left to type in
            return {"button": False, "stage": "catalogus", "why_not_nl": None, "needs_nl": needs,
                    "block_known": conf is not None and conf["base"] is not None}
        if mode != "autocan_bits":
            why = item.get("why_not_autocan_nl") or f"{CANNOT_NL} {LEARN_NL}"
            return {"button": False, "stage": "tool", "why_not_nl": why, "needs_nl": needs}
        if applies != "dit_model" or not self._bits_writer:
            if applies == "model_onbekend":
                return {"button": False, "stage": "kies_model", "needs_nl": [], "models": list(item["models"]),
                        "why_not_nl": "AutoCAN kent je model nog niet, en dit recept is alleen gemeld voor " + " en ".join(str(m).title() for m in item["models"]) + ". Kies je model bovenaan dit scherm; dan kan AutoCAN het zelf."}
            return {"button": False, "stage": "tool", "why_not_nl": f"{CANNOT_NL} {LEARN_NL}", "needs_nl": needs}
        if self._sgw_effective() in SGW_BLOCKS:
            return {"button": False, "stage": "sgw", "why_not_nl": SGW_REFUSAL_NL, "needs_nl": [*SGW_NEEDS_NL, *needs]}
        conf = self._live_confirmed()
        if conf is None:
            if self._live_found() is not None:
                return {"button": False, "stage": "bevestig_blok", "needs_nl": [],
                        "why_not_nl": "AutoCAN vond een blok. Bevestig eerst dat het klopt (bovenaan, bij 'Zoek mijn instellingen'), dan kan je dit aanzetten."}
            return {"button": False, "stage": "zoek_blok", "why_not_nl": "Tik eerst op 'Zoek mijn instellingen' bovenaan, zodat AutoCAN het juiste blok kent.", "needs_nl": []}
        if conf["base"] is None:
            return {"button": False, "stage": "nummering", "why_not_nl": BASE_UNPROVEN_NL, "needs_nl": []}
        return {"button": True, "stage": "klaar", "why_not_nl": None, "needs_nl": []}

    def _public(self, item: dict, car: dict, applies: str, ctx: dict | None, human: bool) -> dict:
        ev = self._evaluate(item, ctx, applies)
        can = self._can_apply(item, applies, self._coding is not None, self._bits_writer)
        steps = self._steps(item, human)
        warnings = list(item["warnings_nl"])
        if item["fields"]:
            warnings.insert(0, INDEX_BASE_WARNING_NL)
        if applies == "ander_model":
            warnings.insert(0, f"Dit recept is gemeld voor: {item['reported_for']}. Voor jouw model is het niet bevestigd.")
        elif applies == "model_onbekend":
            warnings.insert(0, f"Je model is onbekend. Dit recept is gemeld voor: {item['reported_for']}.")
        if item["safety_relevant"]:
            warnings.insert(0, item["safety_note_nl"] or "Dit raakt de veiligheid.")
        extra_conf = item["safety_relevant"]
        return {
            "id": item["id"], "name_nl": item["name_nl"], "what_nl": item["what_nl"], "category": item["category"],
            "state": ev["state"], "state_detail_nl": ev["state_detail_nl"], "how_known": ev["how_known"],
            "reading_nl": ev["reading_nl"], "current": ev["current"], "state_by_base": ev["state_by_base"],
            "can_apply": can, "tool": item["tool"], "hardware_needed": item["hardware_needed"], "risk": item["risk"],
            "safety_relevant": item["safety_relevant"], "extra_confirmation_needed": extra_conf,
            "confidence": item["confidence"], "confidence_label": rc.CONFIDENCE_LABEL_NL[item["confidence"]],
            "confidence_nl": item["confidence_nl"], "sources": list(item["sources"]), "source_note_nl": item["source_note_nl"],
            "reported_for": item["reported_for"], "applies": applies, "requires_alignment": item["requires_alignment"],
            "check_nl": item.get("check_nl", ""),
            "steps_nl": steps, "steps_hidden_nl": AGENT_REFUSAL_NL if item["safety_relevant"] and not human else None,
            "warnings_nl": warnings, "apply": self._apply_info(item, applies),
            "recipe": {"group": item.get("group"), "apply_mode": item["apply_mode"], "fields": [rc.field_json(f) for f in item["fields"]],
                       "catalog_key": item.get("catalog_key") or item.get("autocan_key"), "reading_only": item["reading_only"],
                       "index_base_known": ctx["base"]["base"] if ctx else None},
        }

    def list_functions(self, *, human: bool = False, make: Any = None, model: Any = None, year: Any = None) -> dict:
        car = self.car(make, model, year)
        ctx = self._context()
        out = []
        for item in self._all_items().values():
            applies = self._applies(item, car)
            if applies is None:
                continue
            out.append((RANK[applies], self._public(item, car, applies, ctx, human)))
        out.sort(key=lambda t: (t[0], t[1]["safety_relevant"], rc.CATEGORIES.index(t[1]["category"]), t[1]["id"]))
        items = [p for _, p in out]
        counts = {"totaal": len(items), "aan": sum(1 for i in items if i["state"] == "aan"),
                  "uit": sum(1 for i in items if i["state"] == "uit"), "onbekend": sum(1 for i in items if i["state"] == "onbekend"),
                  "via_autocan": sum(1 for i in items if i["can_apply"] == "ja"),
                  "via_tool": sum(1 for i in items if i["can_apply"] == "via_tool")}
        # what AutoCAN itself can do in the car for this make: only the recipes written for the Alfa body computer read or write;
        # for every other make the list is an explanation with a source and nothing more
        reads_in_car = any(i["recipe"]["apply_mode"] in ("autocan_catalog", "autocan_bits") for i in items)
        if not car["make"]:
            summary = ("AutoCAN kent het merk van je auto nog niet. Verbind met de auto en lees het chassisnummer, "
                       "of kies zelf een merk om de recepten te bekijken.")
        elif not items:
            summary = (f"Voor {car['make']} hebben we geen recepten in onze lijst. Dat betekent niet dat er niets bestaat; "
                       "het betekent dat wij er geen bron voor hebben. Zo'n recept verzinnen we niet.")
        else:
            summary = (f"{counts['totaal']} {'mogelijkheid' if counts['totaal'] == 1 else 'mogelijkheden'} gevonden voor {car['make']}" + (f" {car['model']}" if car["model"] else "")
                       + (f". Van {counts['onbekend']} weten we niet of ze aan staan: dat kan pas na het uitlezen van de proxi "
                          "of door een uitlezing te plakken." if reads_in_car else
                          ". Dit zijn beschrijvingen met bron: AutoCAN legt uit wat er bestaat. Aanzetten kan AutoCAN voor dit merk nog niet, "
                          "en uitlezen of het aan staat ook niet."))
        return {"car": {k: v for k, v in car.items() if k != "makes"}, "items": items, "counts": counts, "summary_nl": summary,
                "reads_in_car": reads_in_car, "explains_dump": any(i["recipe"]["fields"] for i in items),
                "disclaimer_nl": DISCLAIMER_NL,
                "makes_available": sorted({m for it in self._all_items().values() for m in it["makes"]}),
                "proxi": self._proxi_brief(ctx), "block": self.block_status(), "load_errors": list(self.load_errors),
                "geleerd": self.learn.list(car) if self.learn is not None else None}

    @staticmethod
    def _proxi_brief(ctx: dict | None) -> dict:
        if ctx is None:
            return {"loaded": False}
        return {"loaded": True, "source": ctx["source"], "length": len(ctx["data"]), "index_base": ctx["base"]["base"],
                "index_base_method": ctx["base"]["method"]}

    def get(self, fid: Any, *, human: bool = False, make: Any = None, model: Any = None, year: Any = None) -> dict:
        item = self._all_items().get(fid) if isinstance(fid, str) else None
        if item is None:
            raise NotFound("Deze functie bestaat niet.")
        car = self.car(make, model, year)
        applies = self._applies(item, car) or "ander_model"
        return self._public(item, car, applies, self._context(), human)

    # ---- proxi dump + byte view --------------------------------------------------------------------------
    def import_proxi(self, text: Any, index_base: Any = None) -> dict:
        parsed = px.parse_dump(text)
        if index_base is not None and (isinstance(index_base, bool) or index_base not in (0, 1)):
            raise BadRequest("index_base moet 0 of 1 zijn.")
        self._dump = {"data": parsed["data"], "user_base": index_base, "warnings": parsed["warnings"], "ignored": parsed["ignored"],
                      "t": self._clock()}
        return self.proxi_view()

    def clear_proxi(self) -> dict:
        self._dump = None
        return {"loaded": False}

    def _meaning_index(self) -> dict[int, list[dict]]:
        idx: dict[int, list[dict]] = {}
        for it in self._items.values():
            if "alfa_romeo" not in it["makes"]:
                continue
            for f in it["fields"]:
                idx.setdefault(f["byte"], []).append({"item": it, "field": f})
        return idx

    def proxi_view(self) -> dict:
        """Read-only view of the loaded block: every byte with its bits, what the sources say about it and how sure."""
        ctx = self._context()
        if ctx is None:
            return {"loaded": False, "read_only": True, "rows": [],
                    "summary_nl": "Er is nog geen proxi ingelezen. Plak een uitlezing, of lees het blok in AutoCAN."}
        data, binfo = ctx["data"], ctx["base"]
        base = binfo["base"]
        midx = self._meaning_index()
        sit = px.find_output_sit(data)
        sit_idx = {i for h in sit for i in range(h, h + len(px.OUTPUT_SIT))}

        def meanings(byte_no: int, value: int) -> tuple[list[dict], list[dict]]:
            ms = []
            for e in midx.get(byte_no, []):
                it, f = e["item"], e["field"]
                masked = value & f["mask"]
                st = "aan" if masked in f["on"] else ("uit" if masked in f["off"] else "onbekend")
                ms.append({"item_id": it["id"], "name_nl": it["name_nl"], "bits": px.mask_bits(f["mask"]), "label_nl": f["label_nl"],
                           "reading_nl": f["values"].get(masked), "state": "onbekend" if it["reading_only"] else st,
                           "confidence": it["confidence"], "sources": list(it["sources"]),
                           "source_note_nl": it["source_note_nl"], "safety_relevant": it["safety_relevant"],
                           "applies_to": "Giulia/Stelvio"})
            for r in self._readings.get(byte_no, []):
                masked = value & r["mask"]
                ms.append({"item_id": f"uitleg.{byte_no}.{r['mask']:02x}", "name_nl": r["name_nl"], "bits": px.mask_bits(r["mask"]), "label_nl": r["name_nl"],
                           "reading_nl": r["values"].get(masked) or f"Waarde {masked:02X}: betekenis niet bekend", "state": "uitleg",
                           "confidence": r["confidence"], "sources": [r["source"]], "source_note_nl": r["note_nl"], "safety_relevant": False,
                           "applies_to": "Giulia/Stelvio"})
            hs = [{"topic_nl": h["topic_nl"], "source": h["source"], "note_nl": "Alleen het onderwerp van deze byte is bekend, niet de bits."}
                  for h in self._hints.get(byte_no, [])]
            return ms, hs

        rows = []
        known = 0
        for i, v in enumerate(data):
            row = {"index": i, "hex": f"{v:02x}", "bits": px.bits_text(v), "set_bits": px.set_bits(v),
                   "ascii": chr(v) if 0x20 <= v < 0x7F else None, "byte": None, "meanings": [], "hints": [],
                   "header_nl": None, "candidates": None}
            if i in sit_idx:
                row["header_nl"] = ("Vaste tekst OUTPUT-SIT: volgens één forumpost staat die op byte 12 tot 21 en zegt hij "
                                    "niets over wat de auto kan.")
            if base is not None:
                row["byte"] = i + base
                row["meanings"], row["hints"] = meanings(i + base, v)
                if row["meanings"] or row["hints"] or row["header_nl"]:
                    known += 1
            else:
                cands = {}
                for b in (0, 1):
                    ms, hs = meanings(i + b, v)
                    if ms or hs:
                        cands[str(b)] = {"byte": i + b, "meanings": ms, "hints": hs}
                row["candidates"] = cands or None
                if cands or row["header_nl"]:
                    known += 1
            rows.append(row)
        warnings = list(self._dump["warnings"]) if ctx["source"] == "proxi_dump" else []
        if len(data) < SHORTEST_BLOCK:
            warnings.append("Dit blok is korter dan de blokken die eigenaars lieten zien: rond 163 tot 173 bytes op oudere auto's en meer dan 202 op een "
                            "Giulia van 2024. Misschien is niet alles gelezen.")
        if base is None:
            summary = ("De nummering van de bytes (vanaf 0 of vanaf 1) is niet te bepalen uit deze uitlezing. Kies zelf een "
                       "nummering als je die zeker weet; tot dan staat elke byte onder beide mogelijkheden.")
        else:
            summary = (f"{len(data)} bytes, geteld vanaf {base} ({binfo['method']}). Van {known} bytes weten we iets uit de bronnen; "
                       f"van de overige {len(data) - known} niet. Dit is alleen lezen: AutoCAN wijzigt hier niets.")
        return {"loaded": True, "read_only": True, "source": ctx["source"], "length": len(data), "hex": data.hex(),
                "index_base": binfo, "known_rows": known, "unknown_rows": len(data) - known, "rows": rows, "warnings": warnings,
                "ignored_lines": list(self._dump["ignored"]) if ctx["source"] == "proxi_dump" else [],
                "summary_nl": summary, "disclaimer_nl": DISCLAIMER_NL,
                "zeker_proxi": False,
                "note_nl": "Of dit blok echt de proxi is, is niet zeker: AutoCAN leidt dat alleen af uit lengte en inhoud."}

    # ---- plan --------------------------------------------------------------------------------------------
    @staticmethod
    def _want(body: dict, item: dict) -> str | int:
        want = body.get("want", "aan")
        if isinstance(want, str) and want.lower() in ("aan", "uit"):
            return want.lower()
        if isinstance(want, str) and len(want) == 2:
            try:
                return int(want, 16)
            except ValueError:
                pass
        raise BadRequest("Kies 'aan', 'uit' of een waarde van twee hex-tekens (bijvoorbeeld CC).")

    @staticmethod
    def _target(f: dict, current: int, want: str | int) -> int | None:
        """New byte value for one field, or None when the recipe does not say."""
        if isinstance(want, int):
            return want if want in f["values"] or want in f["on"] or want in f["off"] else None
        pool = f["on"] if want == "aan" else f["off"]
        if not pool:
            return None
        tgt = pool[0]
        return (current & ~f["mask"] & 0xFF) | tgt

    def _tool_changes(self, item: dict, ctx: dict | None, want: str | int, applies: str) -> tuple[list[str], list[dict]]:
        lines, structured = [], []
        base = ctx["base"]["base"] if ctx else None
        for f in item["fields"]:
            pool = f["on"] if want == "aan" else f["off"] if want == "uit" else []
            if isinstance(want, str) and not pool:
                lines.append(f"Byte {f['byte']}: de bron noemt geen waarde voor '{want}'.")
                continue
            current = None
            if ctx is not None and base is not None and applies == "dit_model" and 0 <= f["byte"] - base < len(ctx["data"]):
                current = ctx["data"][f["byte"] - base]
            if current is None:
                tgt = (pool[0] if pool else want)
                lines.append(f"Byte {f['byte']} (bits {px.mask_bits(f['mask'])}): zet de gemaskeerde waarde op {tgt:02X}. "
                             f"Lees eerst je eigen waarde: je nummering is niet zeker. {f['label_nl']}".strip())
                continue
            new = self._target(f, current, want)
            if new is None:
                lines.append(f"Byte {f['byte']}: de bron noemt hiervoor geen waarde.")
                continue
            if new == current:
                lines.append(f"Byte {f['byte']} staat al op {current:02X}: niets te wijzigen.")
            else:
                lines.append(f"Byte {f['byte']}: van {current:02X} naar {new:02X} ({f['label_nl']}).")
            structured.append({"byte": f["byte"], "index": f["byte"] - base, "before": f"{current:02x}", "after": f"{new:02x}"})
        return lines, structured

    @staticmethod
    def _did(raw: Any) -> int:
        if isinstance(raw, bool):
            raise BadRequest("Geef het DID als getal of hex-tekst.")
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str):
            try:
                return int(raw.strip().lower().removeprefix("0x"), 16)
            except ValueError:
                pass
        raise BadRequest("Geef het DID als getal of hex-tekst, bijvoorbeeld '2023'.")

    async def plan(self, fid: Any, body: Any = None, *, human: bool = False) -> dict:
        """AutoCAN plan when AutoCAN can write the item, otherwise exact instructions for the right tool."""
        body = body if isinstance(body, dict) else {}
        item = self._all_items().get(fid) if isinstance(fid, str) else None
        if item is None:
            raise NotFound("Deze functie bestaat niet.")
        car = self.car()
        if not car["known"]:
            raise BadRequest("AutoCAN kent je auto nog niet. Verbind met de auto en lees het chassisnummer eerst.")
        applies = self._applies(item, car)
        if applies is None:
            raise Blocked("Dit recept hoort bij een ander merk dan jouw auto.")
        if item["safety_relevant"]:
            if not human:
                raise Blocked(AGENT_REFUSAL_NL)
            if body.get("safety_confirm") is not True:
                raise Blocked(f"{item['safety_note_nl'] or 'Dit raakt de veiligheid.'} {SAFETY_CONFIRM_NL}")
        ctx = self._context()
        head = {"function_id": item["id"], "name_nl": item["name_nl"], "tool": item["tool"], "risk": item["risk"],
                "safety_relevant": item["safety_relevant"], "applies": applies, "confidence": item["confidence"],
                "sources": list(item["sources"]), "requires_alignment": item["requires_alignment"],
                "index_base_warning_nl": INDEX_BASE_WARNING_NL if item["fields"] else None, "disclaimer_nl": DISCLAIMER_NL}
        if item["apply_mode"] == "none" or applies == "ander_model":
            why = (item.get("refusal_nl") or ("Dit recept is voor een ander model dan jouw auto." if applies == "ander_model"
                                              else "AutoCAN voert dit niet uit en heeft hier geen bevestigde werkwijze voor."))
            return {**head, "mode": "geen", "can_apply": "nee", "explain_nl": why, "steps_nl": list(item["steps_nl"]),
                    "warnings_nl": list(item["warnings_nl"]), "after_steps": []}
        want = self._want(body, item) if item["fields"] else "aan"
        lines, structured = self._tool_changes(item, ctx, want, applies) if item["fields"] else ([], [])
        if item["apply_mode"] == "autocan_bits" and self._bits_writer and applies == "dit_model":
            return await self._bits_plan(head, item, body, want, lines, structured, human)
        can_write = (item["apply_mode"] == "autocan_catalog" and self._coding is not None and applies == "dit_model")
        want_off_mask = isinstance(want, str) and want == "uit"
        if can_write and not human and not want_off_mask:
            # Agents never get an AutoCAN write plan for a catalog byte that is not explicitly released for them
            # (policy.AGENT_CODING_ALLOWED_KEYS), whatever the recipe says about its own safety flag.
            from ..agent import policy
            if item["autocan_key"] not in policy.AGENT_CODING_ALLOWED_KEYS:
                raise Blocked(f"'{item['name_nl']}' is niet vrijgegeven voor agents. " + AGENT_REFUSAL_NL)
        if can_write and want_off_mask:
            return {**head, "mode": "tool", "can_apply": "via_tool",
                    "explain_nl": ("AutoCAN kent voor dit item alleen de aan-wijziging. Terugzetten kan met de back-up die AutoCAN "
                                   "vóór het schrijven maakte (Functies > back-ups)."),
                    "changes_nl": lines, "changes": structured, "steps_nl": self._steps(item, human),
                    "warnings_nl": list(item["warnings_nl"]), "after_steps": list(giulia_cat.AFTER_STEPS)}
        if can_write:
            return await self._autocan_plan(head, item, body, want, ctx, lines, structured)
        return {**head, "mode": "tool", "can_apply": "via_tool",
                "explain_nl": f"{CANNOT_NL} {LEARN_NL}",
                "changes_nl": lines, "changes": structured, "steps_nl": self._steps(item, human),
                "warnings_nl": list(item["warnings_nl"]), "after_steps": list(giulia_cat.AFTER_STEPS) if item["fields"] else []}

    async def _autocan_plan(self, head: dict, item: dict, body: dict, want: str | int, ctx: dict | None,
                            lines: list[str], structured: list[dict]) -> dict:
        key = item["autocan_key"]
        fn = next((c for c in giulia_cat.CATALOG if c.key == key), None)
        if fn is None or not fn.plannable:
            raise Blocked(fn.refusal_nl if fn and fn.refusal_nl else "AutoCAN voert dit niet uit.")
        ecu, did_raw = body.get("ecu"), body.get("did")
        conf = self._live_confirmed()
        if (not isinstance(ecu, str) or not ecu or did_raw is None) and conf is not None:
            ecu, did_raw = conf["ecu"], conf["did"]        # the block the human already confirmed; a human can still pick another one
            body = {**body, "index_base": body.get("index_base", conf["base"])}
        if not isinstance(ecu, str) or not ecu or did_raw is None:
            raise BadRequest("Kies de module (ecu) en het DID waarin de proxi staat. AutoCAN raadt dat niet: zoek het eerst met "
                             "de DID-scan op de carrosseriecomputer.")
        did = self._did(did_raw)
        if fn.mask is not None:
            if want != "aan":
                raise BadRequest("Voor dit item kan AutoCAN alleen 'aan' plannen.")
            changes = [{"byte": fn.byte, "or": fn.mask}]
        else:
            if isinstance(want, str) or want not in fn.values:
                raise BadRequest("Kies een van de waarden uit de catalogus: " + ", ".join(f"{k:02X}" for k in fn.values) + ".")
            changes = [{"byte": fn.byte, "value": want}]
        user_base = body.get("index_base")
        try:
            plan = await self._coding.plan(ecu, did, changes, user_base)
        except Blocked as e:
            msg = str(e)
            if "index_base" in msg and ctx is not None and ctx["base"]["base"] is not None and user_base is None:
                b = ctx["base"]
                msg += (f" Je uitlezing wijst naar tellen vanaf {b['base']} ({b['method']}); dat steunt op een forumbewering. "
                        f"Vertrouw je dat, geef dan index_base={b['base']} mee.")
            raise Blocked(msg) from e
        align_state, align_nl = self._align_check()
        first = [align_nl] if self._align is not None and item["requires_alignment"] and align_state != "ok" else []
        return {**head, "mode": "autocan", "can_apply": "ja", "plan": plan, "plan_id": plan.get("plan_id"),
                "changes_nl": lines, "changes": structured,
                "explain_nl": "AutoCAN heeft een plan gemaakt met back-up vooraf, vergelijking en controle achteraf. Niets is geschreven.",
                "apply": {"method": "POST", "path": "/api/coding/apply", "body": {"plan_id": plan.get("plan_id"), "confirm": True},
                          "ui_only": True},
                "warnings_nl": [*first, *plan.get("warnings", []), *item["warnings_nl"]],
                "steps_nl": ["Controleer de vergelijking (voor/na) en bevestig het schrijven zelf in de app.",
                             *plan.get("after_steps", list(giulia_cat.AFTER_STEPS))],
                "after_steps": list(plan.get("after_steps", giulia_cat.AFTER_STEPS))}

    # ---- "Zoek mijn instellingen": read-only search on the body computer, then a human confirms ------------------------------
    def _current_vin(self) -> str | None:
        if self._vin is None:
            return None
        try:
            return self._vin()
        except Exception:  # noqa: BLE001
            return None

    def _live_confirmed(self) -> dict | None:
        """The human's confirmation, only while it is about this car."""
        conf = self._confirmed
        if conf is None or conf["vin"] != self._current_vin():      # another car, or the VIN is no longer known: fail closed
            return None
        return conf

    def _live_found(self) -> dict | None:
        """The found candidate, only while it is about this car: another car must never show this car's states."""
        found = self._found
        return found if found is not None and found["vin"] == self._current_vin() else None

    def _live_scan(self) -> dict | None:
        scan = self._scan
        return scan if scan is not None and scan.get("vin") == self._current_vin() else None

    def _confirmed_identity(self) -> tuple[str, int] | None:
        """(module key, did) of the block a human confirmed for this car, or None. The coding manager asks this before an
        agent may restore a backup."""
        conf = self._live_confirmed()
        return (conf["ecu"], conf["did"]) if conf is not None else None

    def confirmed_did(self) -> int | None:
        """The DID a human confirmed as this car's settings block, or None."""
        conf = self._live_confirmed()
        return conf["did"] if conf else None

    def _on_block_written(self, ecu_key: str, did: int, block: bytes | None) -> None:
        """The module's block changed (`block` = what was read back) or may have changed (`None`: unknown, so the cached copy
        and the human's confirmation can no longer be trusted: search and confirm again)."""
        for name in ("_confirmed", "_found"):
            slot = getattr(self, name)
            if slot is not None and slot["ecu"] == ecu_key and slot["did"] == did:
                if block is None:
                    setattr(self, name, None)
                else:
                    slot["block"] = bytes(block)
        if block is None:
            self._drop_plans()

    def _drop_plans(self) -> None:
        """Pending recipe plans were made on a confirmation that no longer stands."""
        drop = getattr(self._coding, "drop_bits_plans", None)
        if callable(drop):
            drop()

    def aligner(self, wired: Callable[[], bool | None]) -> AlignManager:
        """Alignment of the other modules, on the block a human confirmed for this car (functions/align.py)."""
        async def refresh() -> None:
            if self._refresh is not None:
                await self._refresh()
        self._align = AlignManager(self._coding, self._guard, lambda: list((self._ecus() if self._ecus else None) or []), self._live_confirmed,
                                  self._current_vin, wired, refresh)
        return self._align

    def _align_check(self) -> tuple[str, str]:
        """For the checklist: could AutoCAN also bring the other modules along? Not a hard stop: a garage can do that part."""
        st = self._align.status() if self._align is not None else None
        if st is None or st["verdict"] == "onbekend":
            return "onbekend", _t("Kijk eerst de andere modules na, hieronder bij 'Andere modules afstemmen'. Dat verandert niets. Wijzig pas als stuur, "
                                  "camera, radar en remmen daar te lezen zijn.")
        return ("ok" if st["ready"] else "nee"), st["summary_nl"]

    def body_ecu(self) -> dict | None:
        ecus = []
        if self._ecus is not None:
            try:
                ecus = self._ecus() or []
            except Exception:  # noqa: BLE001
                log.exception("modulelijst kon niet gelezen worden")
        return finder_mod.pick_body_ecu(ecus, self._guard) if self._guard is not None else None

    async def run_scan(self, job: Any, body: dict | None = None) -> dict:
        """Job body: scan the body computer only, read-only. The result is a suggestion, never a fact."""
        body = body if isinstance(body, dict) else {}
        if self._finder is None or not callable(getattr(self._coding, "read", None)):
            raise Blocked("AutoCAN kan hier niet zoeken: er is geen verbinding met de auto.")
        ecu = self.body_ecu()
        if ecu is None:
            raise Blocked("AutoCAN vond geen carrosseriecomputer in de modulelijst van deze auto. Doe eerst een diepe scan "
                          "(Thuis › Details van de scan) en probeer opnieuw.")
        lo, hi = body.get("from", finder_mod.DEFAULT_FROM), body.get("to", finder_mod.DEFAULT_TO)
        self._scan = None
        self._found = None
        self._confirmed = None                 # a new search voids the earlier confirmation: the human confirms what was found now
        self._drop_plans()
        res = await self._finder.run(job, ecu, lo, hi, stop_on_strong=body.get("full") is not True)
        res["t"] = self._clock()
        res["vin"] = self._current_vin()
        self._scan = res
        if res["confident"]:
            best = res["best"]
            read = await self._coding.read(res["ecu"], best["did"])
            self._found = {"ecu": res["ecu"], "ecu_name": res["ecu_name"], "did": best["did"], "block": bytes.fromhex(read["hex"]),
                           "reasons_nl": best["reasons_nl"], "base": best["base"], "anchor": best["anchor"], "vin": res["vin"]}
        job.result = self.block_status()
        job.note("Klaar: " + (job.result["summary_nl"] or "er is gezocht."))
        return job.result

    @staticmethod
    def _candidate_json(c: dict) -> dict:
        return {"did": c["did"], "did_hex": f"{c['did']:04x}", "length": c["length"], "reasons_nl": c["reasons_nl"], "anchor": c["anchor"],
                "base": c["base"], "tier": c["tier"], "stable": c["stable"], "confident": c["confident"], "score": c["score"]}

    def block_status(self) -> dict:
        conf = self._live_confirmed()
        scan = self._live_scan()
        live_found = self._live_found()
        cands = [self._candidate_json(c) for c in (scan or {}).get("candidates", [])]
        block: dict | None = None
        state = "geen"
        summary: str
        if conf is not None:
            state = "bevestigd"
            block = {"ecu": conf["ecu"], "ecu_name": conf["ecu_name"], "did": conf["did"], "did_hex": f"{conf['did']:04x}", "length": len(conf["block"]),
                     "base": conf["base"], "base_source": conf["base_source"], "confirmed": True, "reasons_nl": conf["reasons_nl"],
                     "needs_base_choice": conf["base"] is None}
            if conf["base"] is None:
                summary = "Blok bevestigd, maar de nummering is niet bewezen. Kies die zelf, anders schrijft AutoCAN niets."
            elif conf["base_source"] == "output_sit":
                summary = f"Blok bevestigd. Nummering vanaf {conf['base']}, bewezen door de vaste tekst OUTPUT-SIT."
            else:
                summary = f"Blok bevestigd. Nummering vanaf {conf['base']}, door jou gekozen."
        elif live_found is not None:
            f = live_found
            state = "gevonden"
            block = {"ecu": f["ecu"], "ecu_name": f["ecu_name"], "did": f["did"], "did_hex": f"{f['did']:04x}", "length": len(f["block"]), "base": f["base"],
                     "base_source": "output_sit" if f["anchor"] else None, "confirmed": False, "reasons_nl": f["reasons_nl"],
                     "needs_base_choice": not f["anchor"]}
            summary = ("AutoCAN denkt dit blok gevonden te hebben. Kijk waarom, en bevestig het als het klopt. Tot dan wordt er niets geschreven.")
        elif scan is not None:
            state = "kandidaten" if cands else "niets_gevonden"
            if cands:
                summary = "AutoCAN is niet zeker genoeg. Hieronder staan de mogelijke blokken; kies er zelf één als je het weet."
            else:
                summary = (scan.get("stopped") or "Er is geen blok gevonden dat op je instellingen lijkt.") + " Mogelijk zit het achter een gateway of een andere sessie."
        else:
            summary = "Nog niet gezocht. Tik op 'Zoek mijn instellingen'."
        return {"state": state, "summary_nl": summary, "block": block, "candidates": cands, "ecu": (scan or {}).get("ecu"),
                "checked": (scan or {}).get("checked"), "total": (scan or {}).get("total"), "stopped": (scan or {}).get("stopped"),
                "ecu_name": (scan or {}).get("ecu_name")}

    async def confirm_block(self, body: Any, *, human: bool = False) -> dict:
        """Only a human may say 'this is the proxi'. The numbering is either proven by the OUTPUT-SIT anchor or chosen here."""
        if not human:
            raise Blocked(HUMAN_ONLY_NL)
        body = body if isinstance(body, dict) else {}
        if body.get("confirm") is not True:
            raise Blocked("Bevestig eerst dat dit blok klopt.")
        if not self._bits_writer or not callable(getattr(self._coding, "read", None)):
            raise Blocked("AutoCAN kan hier niet lezen: er is geen verbinding met de auto.")
        ecu_key, did = body.get("ecu"), self._did(body.get("did"))
        ecu = self._coding._ecu(ecu_key)                                 # noqa: SLF001 - same module's lookup, raises NotFound
        if not finder_mod.is_body_ecu(ecu):
            self._guard.check_module_allowed(ecu)                       # an engine/ABS/... module: the guard's own reason
            raise Blocked(f"Module {ecu.get('name') or ecu_key} is niet de carrosseriecomputer. AutoCAN zet recepten alleen op die module.")
        self._guard.check_module_allowed(ecu)
        base_arg = body.get("index_base")
        if base_arg is not None and (isinstance(base_arg, bool) or base_arg not in (0, 1)):
            raise BadRequest("index_base moet 0 of 1 zijn.")
        read = await self._coding.read(ecu_key, did)
        block = bytes.fromhex(read["hex"])
        info = px.resolve_index_base(block)
        anchored = info["base"] is not None and "output_sit" in (info["method"] or "")
        base, source = None, None
        if anchored:
            if base_arg is not None and base_arg != info["base"]:
                raise Blocked(f"Je koos om vanaf {base_arg} te tellen, maar de vaste tekst OUTPUT-SIT in dit blok wijst naar {info['base']}. "
                              "AutoCAN volgt die tegenspraak niet.")
            base, source = info["base"], "output_sit"
        elif base_arg is not None:
            if info["conflict"]:
                raise Blocked("De aanwijzingen in dit blok spreken elkaar tegen. AutoCAN laat niet toe dat je hier een nummering kiest.")
            base, source = base_arg, "mens"
        reasons = list(info["evidence"])
        for c in (self._live_scan() or {}).get("candidates", []):
            if c["did"] == did:
                reasons = [*c["reasons_nl"]]
        self._drop_plans()                                                # plans made on an earlier confirmation do not carry over
        self._confirmed = {"ecu": str(ecu_key), "ecu_name": ecu.get("name"), "did": did, "block": block, "base": base, "base_source": source,
                           "vin": self._current_vin(), "reasons_nl": reasons, "t": self._clock()}
        return self.block_status()

    def forget_block(self, *, human: bool = False) -> dict:
        if not human:
            raise Blocked(HUMAN_ONLY_NL)
        self._confirmed = None
        self._found = None
        self._scan = None
        self._drop_plans()
        return self.block_status()

    # ---- preflight + writing a recipe ---------------------------------------------------------------------------------------
    def _fresh(self, key: str, max_age: float = 5.0) -> float | None:
        if self._signals is None:
            return None
        try:
            v = self._signals(key, max_age)
        except Exception:  # noqa: BLE001
            return None
        return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None

    def _allow_write(self) -> bool:
        try:
            return self._settings is not None and self._settings.get("allow_write") is True
        except Exception:  # noqa: BLE001
            return False

    def _bits_item(self, fid: Any) -> tuple[dict, str]:
        item = self._all_items().get(fid) if isinstance(fid, str) else None
        if item is None:
            raise NotFound("Deze functie bestaat niet.")
        car = self.car()
        applies = self._applies(item, car)
        if applies is None:
            raise Blocked("Dit recept hoort bij een ander merk dan jouw auto.")
        return item, applies

    async def preflight(self, fid: Any, want: Any = "aan", *, human: bool = False) -> dict:
        """The checklist before writing, in plain words. Reads speed/voltage/rpm once; writes nothing."""
        item, applies = self._bits_item(fid)
        if item["safety_relevant"] and not human:
            raise Blocked(AGENT_REFUSAL_NL)
        want = "uit" if want == "uit" else "aan"
        if self._refresh is not None:
            try:
                await self._refresh()
            except Exception:  # noqa: BLE001 - unknown stays unknown
                log.exception("veiligheidssignalen konden niet gelezen worden")
        checks: list[dict] = []

        def add(key: str, label: str, state: str, detail: str, *, hard: bool = False) -> None:
            checks.append({"key": key, "label_nl": label, "state": state, "detail_nl": detail, "hard": hard})

        add("schrijven", "Schrijven staat aan in AutoCAN", "ok" if self._allow_write() else "nee",
            "Aan." if self._allow_write() else "Zet 'Schrijven naar modules' aan bij Instellingen.", hard=True)
        st = self._sgw_effective()
        sgw_state = "nee" if st in SGW_BLOCKS else ("onbekend" if st in (None, "onbekend") else "ok")
        detail = (SGW_REFUSAL_NL if st in SGW_BLOCKS else ("Niet gekend: schrijven kan dan door de module geweigerd worden." if sgw_state == "onbekend"
                  else {"omzeild": "Omzeild (bypass), zoals jij hebt vastgelegd.", "afwezig": "Afwezig, zoals jij hebt vastgelegd."}.get(st, "Geen Security Gateway gezien in de weg.")))
        add("sgw", "Security Gateway laat schrijven toe", sgw_state, detail, hard=True)
        speed = self._fresh("speed", 5.0)
        if speed is None:
            add("stil", "Auto staat stil", "onbekend", "De snelheid is niet gekend: AutoCAN schrijft niet tot ze 0 is.", hard=True)
        elif speed != 0:
            add("stil", "Auto staat stil", "nee", f"De auto rijdt nu {speed:.0f} km/u.", hard=True)
        else:
            add("stil", "Auto staat stil", "ok", "Snelheid 0 gemeten.", hard=True)
        rpm = self._fresh("rpm", 5.0)
        if rpm is None:
            add("motor", "Motor uit", "onbekend", "Het toerental is niet gekend: AutoCAN schrijft niet tot het zeker is dat de motor "
                "uit staat. Contact aan, motor uit, en probeer opnieuw.", hard=True)
        elif rpm > ENGINE_RUNNING_RPM:
            add("motor", "Motor uit", "nee", f"De motor draait nu ({rpm:.0f} toeren). Zet hem uit, contact aan laten.", hard=True)
        else:
            add("motor", "Motor uit", "ok", "De motor draait niet.")
        add("contact", "Contact aan (auto antwoordt)", "ok" if speed is not None else "onbekend",
            "De auto antwoordt op de snelheidsvraag." if speed is not None else "Niet gekend. Contact aan, motor uit, en probeer opnieuw.")
        volt = None
        if self._battery is not None:
            try:
                volt = self._battery()
            except Exception:  # noqa: BLE001 - unknown stays unknown
                volt = None
        if not isinstance(volt, (int, float)) or isinstance(volt, bool):
            volt = None
        if volt is None:
            add("lader", "Acculader (aangeraden)", "onbekend", "De spanning is niet gekend. Sluit een acculader aan en vink dat straks aan.")
        elif volt < 12.2:
            add("lader", "Acculader (aangeraden)", "nee", f"De accu staat op {volt:.1f} V. Sluit een acculader aan: onder 12,2 V weigert AutoCAN.")
        else:
            add("lader", "Acculader (aangeraden)", "ok", f"De accu staat op {volt:.1f} V. Een lader blijft de veiligste keuze.")
        conf = self._live_confirmed()
        if conf is None:
            add("blok", "Blok gevonden en bevestigd", "nee", "Doe eerst 'Zoek mijn instellingen' en bevestig het blok.", hard=True)
        elif conf["base"] is None:
            add("blok", "Blok gevonden en bevestigd", "nee", BASE_UNPROVEN_NL, hard=True)
        else:
            add("blok", "Blok gevonden en bevestigd", "ok", f"Bevestigd op module {conf['ecu_name'] or conf['ecu']}.")
        state, detail = self._align_check()
        add("afstemmen", _t("Andere modules kunnen meegaan"), state, detail)
        blockers = [c["detail_nl"] for c in checks if c["hard"] and c["state"] != "ok"]
        return {"function_id": item["id"], "want": want, "checks": checks, "ok": not blockers, "blockers_nl": blockers,
                "stage": self._apply_info(item, applies)["stage"], "after_steps": list(giulia_cat.AFTER_STEPS)}

    async def _bits_checks(self, ecu: dict) -> None:
        """Checked at plan time and again right before the write. Raises Blocked (Dutch)."""
        if self._refresh is not None:
            try:
                await self._refresh()
            except Exception:  # noqa: BLE001 - the guard refuses on unknown values
                log.exception("veiligheidssignalen konden niet gelezen worden")
        if self._sgw_effective() in SGW_BLOCKS:
            raise Blocked(SGW_REFUSAL_NL)
        rpm = self._fresh("rpm", 5.0)
        if rpm is not None and rpm > ENGINE_RUNNING_RPM:
            raise Blocked(ENGINE_REFUSAL_NL)

    async def _bits_plan(self, head: dict, item: dict, body: dict, want: str | int, lines: list[str], structured: list[dict],
                         human: bool) -> dict:
        """AutoCAN writes one recipe byte: both directions, one change, on the block a human confirmed, with a proven numbering."""
        if want not in ("aan", "uit"):
            raise BadRequest("Kies 'aan' of 'uit'.")
        conf = self._live_confirmed()
        if conf is None:
            raise Blocked(NO_BLOCK_NL)
        if conf["base"] is None:
            raise Blocked(BASE_UNPROVEN_NL)
        for key, val in (("ecu", conf["ecu"]), ("did", conf["did"])):                  # a caller cannot point the write elsewhere
            given = body.get(key)
            if given is None:
                continue
            given = self._did(given) if key == "did" else given
            if given != val:
                raise Blocked("Dit recept schrijft alleen naar het blok dat een mens bevestigde.")
        if not human and body.get("index_base") is not None:
            raise Blocked("De nummering kiest alleen een mens. Geef geen index_base mee.")
        ecu = self._coding._ecu(conf["ecu"])                                           # noqa: SLF001
        self._guard.check_module_allowed(ecu)
        if not finder_mod.is_body_ecu(ecu):
            raise Blocked("AutoCAN schrijft recepten alleen naar de carrosseriecomputer.")
        await self._bits_checks(ecu)                                                  # fresh speed/rpm, Security Gateway, engine
        self._guard.check_coding(ecu, None, True)                                     # noodstop, allow_write, module, speed

        field = item["fields"][0]
        target = (field["on"] if want == "aan" else field["off"])[0]
        base = conf["base"]

        def check_block(fresh: bytes) -> None:
            info = px.resolve_index_base(fresh)
            anchored = info["base"] is not None and "output_sit" in (info["method"] or "")
            if conf["base_source"] == "output_sit" and not (anchored and info["base"] == base):
                raise Blocked("De vaste tekst OUTPUT-SIT staat niet meer op dezelfde plek: de nummering is niet langer bewezen. Zoek je instellingen opnieuw.")
            if conf["base_source"] == "mens" and anchored and info["base"] != base:
                raise Blocked("De vaste tekst OUTPUT-SIT wijst nu naar een andere nummering dan jij koos. AutoCAN schrijft niet.")

        async def gate(ecu_now: dict) -> None:
            await self._bits_checks(ecu_now)

        def still_confirmed() -> None:
            """The same human confirmation this plan was made on must still stand when the plan is applied."""
            now = self._live_confirmed()
            if now is not conf or (now["ecu"], now["did"], now["base"]) != (conf["ecu"], conf["did"], base):
                raise Blocked("De bevestiging van het blok waarop dit plan rust is er niet meer (vergeten, opnieuw gezocht of "
                              "opnieuw bevestigd). AutoCAN schrijft niets: bevestig het blok opnieuw en maak een nieuw plan.")

        change = {"byte": field["byte"], "mask": field["mask"], "target": target, "name": item["name_nl"], "risk": item["risk"]}
        plan = await self._coding.plan_bits(conf["ecu"], conf["did"], change, base, expected=conf["block"], check=check_block, gate=gate,
                                            valid=still_confirmed)
        warnings = [*plan.get("warnings", []), *item["warnings_nl"]]
        if conf["base_source"] == "mens":
            warnings.append(f"Je koos zelf om vanaf {base} te tellen; de inhoud van het blok bewijst dat niet.")
        if not human:
            warnings.append("Een agent maakte dit plan. Een mens kan elke wijziging terugzetten bij Functies.")
        return {**head, "mode": "autocan", "can_apply": "ja", "want": want, "plan": plan, "plan_id": plan.get("plan_id"),
                "changes_nl": lines, "changes": structured,
                "explain_nl": ("AutoCAN heeft een plan gemaakt met back-up vooraf, vergelijking en controle achteraf. Er is nog niets geschreven."
                               if plan.get("diff") else f"Deze functie staat al {want}: er valt niets te wijzigen."),
                "nothing_to_do": not plan.get("diff"),
                "apply": {"method": "POST", "path": "/api/coding/apply", "body": {"plan_id": plan.get("plan_id"), "confirm": True},
                          "ui_only": True, "agent_tool": "apply_coding", "restore": "POST /api/coding/backups/{backup}/restore {confirm:true}"},
                "warnings_nl": warnings, "steps_nl": ["Controleer de wijziging en bevestig het schrijven.", *plan.get("after_steps", [])],
                "after_steps": list(plan.get("after_steps", giulia_cat.AFTER_STEPS))}
