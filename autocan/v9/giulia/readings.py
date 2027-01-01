"""Two read-outs that need more than a number: the oil level of an engine without a (usable) dipstick, and the particulate filter of the diesel.

The steps come from the handbook of the Stelvio of 2017, which has the same engines. A reading is only shown next to what it may be compared
with; AutoCAN never says that an oil level is fine, because no source gives the height of MIN and MAX at the sensor."""
from __future__ import annotations

from typing import Any

from ...i18n import t as _t
from ...kb import model_facts
from ...session.errors import BadRequest
from ...vehicles.probe import ask_command

OIL = {
    "2.0": {"notch_ml": 250, "steps_nl": ["Zet de auto vlak.", "Laat de motor ongeveer 5 minuten draaien, tot boven 80 graden. Zet hem dan uit.",
                                          "Start opnieuw en laat de motor ongeveer 2 minuten stationair draaien.", "Lees nu het peil."],
            "values": ("alfa_motorolie_peil_in_liter", "alfa_motorolie_peil_in_millimeter"), "warm": "alfa_motorolie_temperatuur"},
    "2.2": {"notch_ml": 150, "steps_nl": ["Zet de auto vlak.", "Rijd tot de motor warm is: de olietemperatuur staat op het tweede streepje.", "Zet de motor uit en wacht minstens 3 minuten.",
                                          "Zet het contact aan zonder te starten en wacht 20 seconden.", "Lees nu het peil."],
            "values": ("alfa_motorolie_peil_in_millimeter",), "warm": "alfa_koelvloeistof_temperatuur"},
}
OIL_NOTES = ["Op het scherm van de auto zie je het peil in 6 streepjes: 1 is MIN en 6 is MAX. Je vindt het bij Apps, My Car, Oliepeil.",
             "Vul in kleine beetjes bij en ga nooit boven MAX.",
             "Blijft het peil fout terwijl je alles goed deed, dan moet de dealer de sensor bijwerken."]
WARM_C = 80
DPF = ("vulling", "regeneratie_bezig", "afstand_sinds_de_laatste_regeneratie", "gemiddelde_afstand_tussen_regeneraties", "aantal_regeneraties", "afgebroken_regeneraties")
BUSY_NL = "De auto brandt nu zijn roetfilter schoon. Rij door en zet de motor liever niet uit tot dit klaar is."


def guide(engine: str | None) -> dict | None:
    """What the screen can offer for this engine without a car: the steps, and whether there is a particulate filter to read."""
    o = OIL.get(engine or "")
    if o is None:
        return None
    return {"engine": engine, "notch_ml": o["notch_ml"], "steps_nl": o["steps_nl"], "notes_nl": OIL_NOTES, "dpf": engine == "2.2", "source": model_facts.source("st17")}


async def read(session: Any, engine: str | None, what: Any, vin: str | None = None) -> dict:
    """Ask the values behind one of the two read-outs now. Read requests only (service 22). `vin` is that of the car whose card was used."""
    if what not in ("olie", "roetfilter") or engine not in OIL or (what == "roetfilter" and engine != "2.2"):
        raise BadRequest(_t("Dat kan AutoCAN voor deze motor niet lezen."))
    session._refuse_while_writing()
    ad = session._diag()
    now = (session.vehicle or {}).get("vin")
    if vin and now and vin != now:
        raise BadRequest(_t("Dit is niet de auto die nu verbonden is."))
    o = OIL[engine]
    wanted = [*o["values"], o["warm"]] if what == "olie" else [f"alfa_roetfilter_{x}" for x in DPF]
    got: dict[str, dict] = {}
    for c in session.vehicles.profile().commands:
        sigs = [s for s in c.signals if s.id in wanted] if c.layer == "ingebouwd" else []
        if not sigs or c.unsupported:
            continue
        state, payload, _nrc = await ask_command(ad, c)
        data = c.response_data(payload) if payload else None
        for s in sigs:
            d = s.decode(data, payload) if data is not None else None
            got[s.id] = {"id": s.id, "name": s.label_nl or s.name, "value": d.value if d is not None and d.ok else None, "unit": (d.unit if d is not None else None) or "",
                         "state": state, "uncertain": s.confidence == "uncertain"}
    items = [got[k] for k in wanted if k in got]
    out: dict = {"what": what, "items": items, "answered": any(i["value"] is not None for i in items), "note_nl": None, "level": "info"}
    if what == "olie":
        warm = (got.get(o["warm"]) or {}).get("value")
        if isinstance(warm, (int, float)) and warm < WARM_C:
            out.update(note_nl="De motor is nog niet warm genoeg. Dan klopt het gemeten peil niet.", level="warn")
    elif isinstance(busy := (got.get("alfa_roetfilter_regeneratie_bezig") or {}).get("value"), (int, float)) and busy > 0:
        out.update(note_nl=BUSY_NL, level="warn")
    return out
