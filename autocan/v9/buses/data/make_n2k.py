"""Makes nmea2000.json.gz from canboat.json (https://github.com/canboat/canboat, Apache-2.0). Run by hand when canboat changes:

    python -I make_n2k.py canboat.json nmea2000.json.gz

Kept: the standard messages (no maker's own ones), the fields with their place, scale and word lists. Changed: one compact list per field
and everyday units (degrees, °C, kPa).
"""
import gzip
import json
import math
import sys

UNITS = {"deg": ("°", 1, 0), "K": ("°C", 1, -273.15), "rad": ("°", 180 / math.pi, 0), "rad/s": ("°/s", 180 / math.pi, 0), "Pa": ("kPa", 0.001, 0)}
SKIP = {"RESERVED", "SPARE"}
DOUBTFUL = {"Fields", "FieldLengths", "Resolution"}


def field(f: dict) -> list:
    unit, by, plus = UNITS.get(f.get("Unit", ""), (f.get("Unit", ""), 1, 0))
    tops = sum(1 for k in ("UnknownValue", "OutOfRangeValue", "ReservedValue") if k in f)        # top values that mean "no value"
    bits = f.get("BitLength") or 0
    return [f["Name"], f["FieldType"], bits, round(f.get("Resolution", 1) * by, 15), round(f.get("Offset", 0) * by + plus, 9),
            int(bool(f.get("Signed")) and not f.get("Offset")), unit,          # with an offset the raw number has no sign (excess-K)
            f.get("LookupEnumeration") or f.get("LookupBitEnumeration") or "", tops, f.get("Match")]


def main(src: str, dst: str) -> None:
    doc = json.load(open(src, encoding="utf-8"))
    pgns, used = {}, set()
    for p in doc["PGNs"]:
        fields = p.get("Fields") or []
        if p["PGN"] < 0x1ED00 or p["Type"] not in ("Single", "Fast") or p.get("Fallback") or any(f["Name"] == "Manufacturer Code" for f in fields):
            continue
        rows = [field(f) for f in fields]
        used |= {r[7] for r in rows}
        pgns.setdefault(str(p["PGN"]), []).append({
            "name": p["Description"], "fast": p["Type"] == "Fast", "len": p.get("Length") or p.get("MinLength") or 8, "f": rows,
            "unsure": bool(DOUBTFUL & set(p.get("Missing", []))),
            "repeat": [p["RepeatingFieldSet1StartField"] - 1, p["RepeatingFieldSet1Size"], p.get("RepeatingFieldSet1CountField", 0) - 1]
            if p.get("RepeatingFieldSet1Size") else None})
    words = {e["Name"]: {str(v["Value"]): v["Name"] for v in e["EnumValues"]} for e in doc["LookupEnumerations"] if e["Name"] in used}
    words |= {e["Name"]: {str(v["Bit"]): v["Name"] for v in e["EnumBitValues"]} for e in doc["LookupBitEnumerations"] if e["Name"] in used}
    out = {"source": "https://github.com/canboat/canboat", "version": doc["Version"], "licence": "Apache-2.0", "pgns": pgns, "words": words}
    with open(dst, "wb") as fh:
        fh.write(gzip.compress(json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9, mtime=0))
    print(len(pgns), "PGNs,", len(words), "word lists")


if __name__ == "__main__":
    main(*sys.argv[1:3])
