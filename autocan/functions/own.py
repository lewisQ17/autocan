"""From "what changed?" to a setting a person can put on: learning on any car, without typing bytes.

1. `Hunt`: read what a module tells (before), change ONE thing in the car, read the same numbers again (after). What changes by itself is left out.
2. `OwnSettings`: a learned recipe that knows its module and number can be looked up in this car and put on or back. The write itself is
   CodingManager.plan_critical + apply: a person, the module's name typed, standing still, engine off, a cable, a backup first, read back after.
   Nothing is written when this car's block does not look like the one it was learned on."""
from __future__ import annotations

from typing import Any, Callable

from ..core.model import AdapterError, Blocked
from ..i18n import t as _t
from ..service.forbidden import text_forbidden
from ..service.roles import role_of
from ..session.errors import BadRequest
from .learn import PROV_IMPORTED, LearnStore, clean_where, part_family, setting_changes, setting_state

# Where makes tend to keep settings; a guess to save time, the whole range can be chosen as well.
RANGES = {"snel": (0x0100, 0x0FFF), "alles": (0x0100, 0xEFFF)}
MAX_SHOWN = 100


class Hunt:
    def __init__(self, session: Any):
        self.s = session
        self._before: dict[str, dict[int, str]] = {}
        self._of: dict[str, tuple] = {}              # of which car and connection: another car has other values, and none of them is "what changed"

    def _car(self) -> tuple:
        return (getattr(self.s, "vehicle", None) or {}).get("vin"), id(self.s._diag())

    def status(self, key: str) -> dict:
        return {"ecu": key, "before": len(self._before.get(key) or {})}

    def start_before(self, key: str, how: Any) -> dict:
        if how not in RANGES:
            raise BadRequest(_t("Kies snel of alles."))
        lo, hi = RANGES[how]
        job = self.s.didscan_start(key, {"from": lo, "to": hi})
        self._before.pop(key, None)
        self._of[key] = self._car()
        return job

    def keep_before(self, key: str) -> dict:
        """After the scan: remember what stood still. A number that changes by itself is a measurement, not a setting."""
        if self._of.get(key) != self._car():
            raise BadRequest(_t("De verbinding of de auto is veranderd. Begin opnieuw bij stap 1."))
        found = self.s.didscan.results(key)["dids"]
        self._before[key] = {d["did"]: d["value"] for d in found if not d.get("changed") and not 0xF180 <= d["did"] <= 0xF19F}
        return self.status(key)

    def after(self, key: str) -> dict:
        """Start the second reading: only the numbers that answered before."""
        before = self._before.get(key)
        if not before:
            raise BadRequest(_t("Lees eerst alles uit vóór je iets verandert."))
        if self._of.get(key) != self._car():
            raise BadRequest(_t("De verbinding of de auto is veranderd. Begin opnieuw bij stap 1."))

        async def run(job: Any) -> None:
            rows, lost = [], 0
            for n, (did, old) in enumerate(before.items()):
                if n % 100 == 0 and (why := await self.s._didscan_safety()):
                    raise BadRequest(why)
                job.progress = n / len(before)
                try:
                    new = (await self.s.coding.read_only(key, did)).hex()
                    if new != old and (await self.s.coding.read_only(key, did)).hex() != new:
                        continue                                 # still moving: a measurement
                except AdapterError:
                    lost += 1
                    continue
                if new.lower() != old.lower():
                    rows.append({"did": did, "before": old, "after": new, "length": len(new) // 2, "same_length": len(new) == len(old)})
            job.result = {"ecu": key, "changed": rows[:MAX_SHOWN], "more": max(0, len(rows) - MAX_SHOWN), "checked": len(before), "lost": lost}
        return self.s.jobs.start("setting_hunt", run).to_json()


class OwnSettings:
    def __init__(self, session: Any, learn: Callable[[], LearnStore], car: Callable[[], dict | None]):
        self.s, self._learn, self._car = session, learn, car

    def where(self, body: Any) -> dict | None:
        """{ecu, did} of a request -> where the setting lives, filled in from the module that answered (never from the request)."""
        if not isinstance(body, dict):
            return None
        ecu = self.s._ecu(body.get("ecu"))
        got = clean_where({"module": self.s.guard._reported_name(ecu) or ecu.get("name"), "did": body.get("did"), "part": self._part(ecu),
                           **{k: ecu.get(k) for k in ("tx_id", "rx_id", "extended", "bus")}})
        if got is None:
            raise BadRequest(_t("Dit nummer kan geen instelling zijn."))
        return got

    @staticmethod
    def _part(ecu: dict) -> str:
        return part_family(next((i.get("value") for i in ecu.get("identification") or [] if isinstance(i, dict) and i.get("did") == 0xF187), ""))

    def _same_kind(self, rec: dict, w: dict, ecu: dict) -> bool:
        """For what somebody else learned: is this the same kind of computer? The part number says so; without it only a car of about the same year will do."""
        if w["role"] != role_of(ecu) or not (rec.get("dumps") or {}).get("length"):
            return False
        here = self._part(ecu)
        if w.get("part") and here:
            return part_family(w["part"]) == here
        y, mine = (rec.get("car") or {}).get("year"), (self._car() or {}).get("year")
        return type(y) is int and type(mine) is int and abs(y - mine) <= 2

    def _find(self, rid: str) -> tuple[dict, dict]:
        rec = self._learn().raw(rid)
        pub = self._learn()._public(dict(rec), self._car())
        if pub["can_apply"] != "ja":
            raise Blocked(_t("Dit recept hoort bij een ander model, of het weet niet in welke computer de instelling zit."))
        w = clean_where(rec.get("where"))
        seen = ((getattr(self.s, "vehicle", None) or {}).get("ecus") or []) if w else []
        ecu = next((e for e in seen if e.get("tx_id") == w["tx_id"] and e.get("rx_id") == w["rx_id"] and bool(e.get("extended")) == w["extended"]), None)
        if ecu is None:
            raise BadRequest(_t("De computer van deze instelling is niet gevonden in je auto. Scan je auto eerst volledig."))
        foreign = rec.get("provenance") == PROV_IMPORTED or pub["fits"] != "deze_auto"
        return {**rec, "where": w, "foreign": foreign, "same_kind": not foreign or self._same_kind(rec, w, ecu)}, ecu

    async def _read(self, rid: str) -> tuple[dict, dict, str]:
        rec, ecu = self._find(rid)
        block = await self.s.coding.read_only(ecu["key"], rec["where"]["did"])
        state = setting_state(rec["changes"], block, (rec.get("dumps") or {}).get("length"), whole=rec["foreign"])
        return rec, ecu, state if rec["same_kind"] else "anders"

    async def state(self, rid: str) -> dict:
        _rec, ecu, state = await self._read(rid)
        return {"id": rid, "state": state, "module": ecu.get("name"), "state_nl": {
            "na": _t("Staat nu zoals ná de wijziging."), "voor": _t("Staat nu zoals vóór de wijziging."),
            "anders": _t("AutoCAN herkent dit niet in jouw auto. Er wordt dus niets veranderd.")}[state]}

    async def plan(self, rid: str, want: Any, *, human: bool) -> dict:
        if not human:
            raise Blocked(_t("Dit kan alleen een mens, in de AutoCAN-app zelf."))
        if want not in ("na", "voor"):
            raise BadRequest(_t("Kies aanzetten of terugzetten."))
        rec, ecu, state = await self._read(rid)
        why = text_forbidden(f"{rec.get('name')} {rec.get('note')}")
        if why:
            raise Blocked(why)
        if state == "anders":
            raise Blocked(_t("AutoCAN herkent dit niet in jouw auto. Er wordt dus niets veranderd."))
        if state == want:
            raise BadRequest(_t("Dit staat al zo."))
        if self.s.guard._coding_class(ecu)[0] != "carrosserie":
            raise Blocked(_t("Een geleerde instelling schrijft AutoCAN alleen in een comfortcomputer. In een rijkritische module doe je dat zelf, bij Coderen van die module."))
        plan = await self.s.coding.plan_critical(ecu["key"], rec["where"]["did"], setting_changes(rec["changes"], want), human=True)
        if rec["foreign"]:
            plan["warnings"].insert(0, _t("Dit is geleerd op een andere auto van hetzelfde model. Op jouw auto is het niet geprobeerd."))
        return {**plan, "name": rec.get("name"), "want": want, "module": ecu.get("name"), "ecu": ecu["key"]}
