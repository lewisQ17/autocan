"""Inspection per country on top of Insights.keuring(), and which self tests of the car are finishing right now.

Each rule says where it was read. What we could not open is said as not known, and the last word is always the inspection station's.
The conditions per self test are generic driving knowledge, not the exact conditions of a manufacturer. Only reading: nothing forces a test.
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from ...core.model import AdapterError, NotConnected
from ...extras.common import JsonStore
from ...i18n import t as _t
from ...kb import obd_info
from ...protocols.obd import Obd
from ...session.errors import BadRequest

EU = {"name": "Richtlijn 2014/45/EU, bijlage I", "url": "https://eur-lex.europa.eu/eli/dir/2014/45/oj"}
RULES: dict[str, dict] = {
    "be": {"name_nl": "België", "sources": [EU], "lines_nl": [
        "Europa laat de keuring de uitstoot meten aan de uitlaat of de auto uitlezen. Meldt de auto een duidelijke storing, dan is dat een gebrek.",
        "Hoe het station het precies doet, verschilt per gewest en per type auto. Vraag het na als je twijfelt."]},
    "nl": {"name_nl": "Nederland", "sources": [{"name": "APK-handboek van de RDW, geluid en milieu", "url": "https://apk-handboek.rdw.nl/personenautos/motor/geluid-en-milieu"}], "lines_nl": [
        "De keurmeester leest de auto uit. Dat is in orde als er geen opgeslagen P-codes zijn en alle zelftests klaar zijn.",
        "Is dat niet zo, dan volgt er alsnog een meting aan de uitlaat. Een niet klare zelftest is dus op zich nog geen afkeuring.",
        "Bij een diesel met roetfilter moet het roetfilter goed werken."]},
    "de": {"name_nl": "Duitsland", "sources": [{"name": "StVZO, bijlage VIIIa", "url": "https://www.gesetze-im-internet.de/stvzo_2012/anlage_viiia.html"}], "lines_nl": [
        "Bij auto's met boorddiagnose kijkt de keurder naar de gegevens van de motorcomputer en naar de opgeslagen foutcodes. Het gedrag van de uitlaatgassen hoort er ook bij.",
        "Hoe zwaar een niet klare zelftest telt, hebben we niet in de wettekst gevonden."]},
    "uk": {"name_nl": "Verenigd Koninkrijk", "sources": [{"name": "MOT inspection manual, deel 8", "url": "https://www.gov.uk/guidance/mot-inspection-manual-for-private-passenger-and-light-commercial-vehicles/8-nuisance"}], "lines_nl": [
        "Het motorlampje moet aangaan met het contact en daarna uitgaan. Werkt het niet of blijft het branden, dan is dat een ernstig gebrek en zakt de auto.",
        "Dat geldt voor benzineauto's vanaf 1 juli 2003 en voor diesels en gas vanaf 1 juli 2008.",
        "Over niet klare zelftests staat er niets in de handleiding van de keuring."]},
    "us": {"name_nl": "Verenigde Staten", "sources": [{"name": "EPA420-R-01-015, leidraad voor de staten", "url": "https://nepis.epa.gov/Exe/ZyPDF.cgi?Dockey=P1002KRN.pdf"}], "lines_nl": [
        "De federale leidraad laat twee niet klare zelftests toe voor bouwjaar 1996 tot 2000 en een voor bouwjaar 2001 en later. De doorlopende tests tellen niet mee.",
        "Een staat mag strenger zijn. Kijk de regels van jouw staat na.",
        "Permanente foutcodes kun je niet wissen. Ze verdwijnen pas als de auto zelf ziet dat de fout weg is."]},
}
CONTINUOUS = ("Verbrandingsmislukkingen (misfire)", "Brandstofsysteem", "Componenten")

# monitor name of kb.obd_info -> (what to do, conditions we can see: key, op, number, text)
_WARM = ("coolant_temp", ">=", 75, "motor warm")
_RUN = ("rpm", ">=", 400, "motor draait")
HOW: dict[str, tuple[str, tuple]] = {
    CONTINUOUS[0]: ("Loopt altijd mee zolang de motor draait. Rij gewoon.", (_RUN,)),
    CONTINUOUS[1]: ("Loopt altijd mee. Rij tien minuten met een warme motor.", (_RUN, _WARM)),
    CONTINUOUS[2]: ("Loopt altijd mee zolang de motor draait.", (_RUN,)),
    "Katalysator": ("Rij met een warme motor vijf tot tien minuten rustig tussen 60 en 90 km per uur, met een gelijk gaspedaal.", (_WARM, ("speed", ">=", 60, "minstens 60 km per uur"), ("speed", "<=", 95, "niet sneller dan 95 km per uur"))),
    "Verwarmde katalysator": ("Start de motor helemaal koud en laat hem een paar minuten draaien.", (_RUN, ("run_time", "<=", 300, "minder dan 5 minuten na de start"))),
    "Brandstofdampsysteem (EVAP)": ("Laat de auto een nacht staan met de tank tussen een kwart en driekwart vol. Start koud en rij rustig. Dit is meestal de laatste die klaar is.",
                                    (("fuel_level", ">=", 15, "tank minstens 15 procent vol"), ("fuel_level", "<=", 85, "tank hoogstens 85 procent vol"))),
    "Secundaire luchtinblazing": ("Start de motor helemaal koud en laat hem een paar minuten stationair draaien.", (_RUN, ("run_time", "<=", 300, "minder dan 5 minuten na de start"))),
    "Roetfilter benzine (GPF) / A/C-koudemiddel": ("Rij met een warme motor een kwartier op de grote weg en laat daarna het gas los zonder te remmen.", (_WARM, ("speed", ">=", 60, "minstens 60 km per uur"))),
    "Zuurstofsensor": ("Rij met een warme motor een paar minuten gelijkmatig en laat af en toe het gas los.", (_WARM, ("speed", ">=", 40, "minstens 40 km per uur"))),
    "Zuurstofsensor-verwarming": ("Start koud en laat de motor twee tot drie minuten stationair draaien.", (_RUN,)),
    "EGR / variabele kleptiming": ("Rij met een warme motor rond 80 km per uur en laat de auto dan uitbollen tot 30 zonder te remmen. Doe dat enkele keren.", (_WARM, ("speed", ">=", 30, "minstens 30 km per uur"))),
    "NMHC-katalysator": ("Rij met een warme motor een kwartier op de grote weg.", (_WARM, ("speed", ">=", 60, "minstens 60 km per uur"))),
    "NOx/SCR-monitor": ("Rij met een warme motor twintig minuten gelijkmatig op de grote weg. Er moet genoeg AdBlue in zitten.", (_WARM, ("speed", ">=", 60, "minstens 60 km per uur"))),
    "Turbodruk (boost)": ("Trek met een warme motor een paar keer stevig op, waar het mag en veilig is.", (_WARM,)),
    "Uitlaatgassensor": ("Rij met een warme motor tien minuten gelijkmatig.", (_WARM, ("speed", ">=", 40, "minstens 40 km per uur"))),
    "Roetfilter (DPF)": ("Rij met een warme motor een half uur op de grote weg, zodat het filter zich kan reinigen.", (_WARM, ("speed", ">=", 60, "minstens 60 km per uur"))),
}
# these also need a start with a fully cold engine, or a night of standing still: that cannot be read, so we never say "can run now"
COLD = {"Verwarmde katalysator", "Brandstofdampsysteem (EVAP)", "Secundaire luchtinblazing", "Zuurstofsensor-verwarming"}
_LIVE = {"rpm": 0x0C, "speed": 0x0D, "coolant_temp": 0x05, "run_time": 0x1F, "fuel_level": 0x2F}
# in-use counters (service 09, infotype 08 petrol / 0B diesel): name of the counter pair -> what it is about
IUPR_NL = {"CAT1": "Katalysator bank 1", "CAT2": "Katalysator bank 2", "O2S1": "Zuurstofsensor bank 1", "O2S2": "Zuurstofsensor bank 2", "EGR": "EGR", "AIR": "Secundaire lucht", "EVAP": "Tankdamp",
           "SO2S1": "Achterste zuurstofsensor bank 1", "SO2S2": "Achterste zuurstofsensor bank 2", "HCCAT": "NMHC-katalysator", "NCAT": "NOx-katalysator", "NADS": "NOx-opslag", "PM": "Roetfilter",
           "EGS": "Uitlaatgassensor", "EGSENSOR": "Uitlaatgassensor", "BP": "Turbodruk", "FUEL": "Brandstofsysteem"}


def allowed_open(country: str, year: int | None) -> int | None:
    """How many self tests may still be open. None: no such number, or the model year is not known."""
    if country != "us" or not year or year < 1996:
        return None
    return 2 if year <= 2000 else 1


class Inspection:
    def __init__(self, session: Any, home: Path):
        self.s = session
        self._store = JsonStore(Path(home) / "keuring.json", lambda: {"country": "be"})
        if not isinstance(self._store.data, dict) or self._store.data.get("country") not in RULES:
            self._store.data = {"country": "be"}

    def set_country(self, country: Any) -> dict:
        if country not in RULES:
            raise BadRequest(_t("Kies een land uit de lijst."))
        self._store.data = {"country": country}
        self._store.save()
        return self.view()

    def view(self) -> dict:
        v = self.s.vehicle
        out = self.s.insights.keuring(v)
        country = self._store.data["country"]
        year = ((v or {}).get("vin_info") or {}).get("model_year")
        open_ = [m for m in (v or {}).get("readiness") or [] if m.get("available") and m.get("complete") is False and m.get("name_nl") not in CONTINUOUS]
        may = allowed_open(country, year if isinstance(year, int) else None)
        checks, lines = [dict(c) for c in out["checks"]], list(out["lines"])
        others = [c for c in checks if c["naam"] != "Keuringstests"]
        if open_ and may is not None and len(open_) <= may:
            for c in checks:
                if c["naam"] == "Keuringstests":
                    c["ok"] = True
            lines.append(f"Voor bouwjaar {year} mogen er {may} zelftests niet klaar zijn. Deze auto zit daar niet boven.")
            out["verdict"] = "niet klaar" if any(c["ok"] is False for c in others) else "onbekend" if any(c["ok"] is None for c in others) else "klaar"
        elif open_ and country == "nl" and not any(c["ok"] is False for c in others):
            out["verdict"] = "onbekend"
            lines.append("In Nederland volgt dan een meting aan de uitlaat. Die beslist.")
        return {**out, "checks": checks, "lines": lines, "country": country, "rules_nl": RULES[country]["lines_nl"], "sources": RULES[country]["sources"],
                "countries": [{"id": k, "name_nl": r["name_nl"]} for k, r in RULES.items()], "connected": self.s.conn.connected_adapter() is not None}

    async def monitors(self) -> dict:
        """PID 01 (since clearing) and 41 (this trip) right now, with what each open test still needs."""
        self.s._refuse_while_writing()
        obd = Obd(self.s._diag())
        seen: dict[str, float] = {}
        for key, pid in _LIVE.items():
            now = time.time()
            value = self.s.bus.fresh(key, 2.0)
            if value is None:
                try:
                    await self.s._script_read_pid(pid)
                except NotConnected:
                    raise
                except AdapterError:
                    continue
                sig = self.s.bus.get(key)
                value = sig.value if sig is not None and sig.t >= now else None
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                seen[key] = value

        async def bits(pid: int) -> list[dict]:
            try:
                got = await obd.read_pid(pid)
            except NotConnected:
                raise
            except AdapterError:
                return []
            return max((obd_info.readiness(b) for b in got.values()), key=lambda ms: sum(m["available"] for m in ms), default=[])
        since, trip = await bits(0x01), {m["name_nl"]: m for m in await bits(0x41)}
        items = []
        for m in since:
            if not m["available"]:
                continue
            how, conds = HOW.get(m["name_nl"], ("Gewoon rijden in meerdere ritten.", ()))
            now_ = [{"text_nl": text, "ok": None if k not in seen else (seen[k] >= n if op == ">=" else seen[k] <= n)} for k, op, n, text in conds]
            items.append({"name_nl": m["name_nl"], "done": m["complete"], "trip": (trip.get(m["name_nl"]) or {}).get("complete"), "how_nl": how, "conditions": now_,
                          "possible_now": m["name_nl"] not in COLD and bool(now_) and all(c["ok"] for c in now_)})
        items.sort(key=lambda i: (bool(i["done"]), not i["possible_now"]))
        return {"items": items, "open": sum(1 for i in items if not i["done"]), "values": seen, "at": time.time()}

    async def counters(self) -> dict:
        """How often the car finished each self test compared with how often it could have (service 09)."""
        obd = Obd(self.s._diag())
        rows: list[dict] = []
        from ...protocols.obd import parse_ipt
        for infotype in (0x08, 0x0B):
            try:
                got = await obd.vehicle_info(infotype)
            except NotConnected:
                raise
            except AdapterError:
                continue
            for data in got.values():
                pairs = {c["name"]: c["value"] for c in parse_ipt(infotype, data)}
                for name, done in pairs.items():
                    could = pairs.get(name.replace("COMP", "COND"))
                    if "COMP" in name and could is not None:
                        rows.append({"name_nl": IUPR_NL.get(name.replace("COMP", ""), name), "done": done, "possible": could, "ratio": round(done / could, 3) if could else None})
            if rows:
                break
        return {"items": rows}
