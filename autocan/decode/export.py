"""Export what automatic decoding knows, as a DBC file and as an OBDb-style JSON. Pure functions over the message JSON."""
from __future__ import annotations

import re

_NAME = re.compile(r"[^A-Za-z0-9_]+")
EXPORT_KINDS = ("waarde", "vlag", "teller", "checksum")
OBDB_NOTE = ("Afgeleid van het formaat van OBDb (https://github.com/OBDb/.schemas, signals.json), maar geen geldig OBDb-bestand: "
             "OBDb beschrijft vragen aan de auto (hdr + cmd), dit zijn berichten die de auto uit zichzelf stuurt, dus 'cmd' ontbreekt "
             "en 'hdr' is het bericht-id. 'bix' telt hier vanaf bit 7 van byte 0; het schema zegt niet vanaf welk bit OBDb telt, ook "
             "niet bij 'blsb'. Niets hiervan is op een echte auto nagekeken.")


def _clean(name: str, fallback: str) -> str:
    s = _NAME.sub("_", name).strip("_")
    if not s:
        return fallback
    return f"S_{s}" if s[0].isdigit() else s


def _signal_name(f: dict, used: set[str]) -> str:
    base = f.get("name") or (f"{f['matched_signal']}_{f['start']}" if f.get("matched_signal") else f"F{f['start']}_{f['len']}")
    name = _clean(str(base), f"F{f['start']}_{f['len']}")
    out, i = name, 2
    while out in used:
        out, i = f"{name}_{i}", i + 1
    used.add(out)
    return out


def _limits(f: dict) -> tuple[float, float]:
    n = f["len"]
    lo, hi = (-(1 << (n - 1)), (1 << (n - 1)) - 1) if f["signed"] else (0, (1 << n) - 1)
    a, b = lo * f["scale"] + f["offset"], hi * f["scale"] + f["offset"]
    return min(a, b), max(a, b)


def _num(v: float) -> str:
    return f"{v:.10g}"


def _comment(f: dict) -> str:
    parts = [f"bron: {f['source']}", f"zekerheid: {f['confidence']}", f"soort: {f['kind']}"]
    if f.get("meaning_nl"):
        parts.append(str(f["meaning_nl"]))
    return "; ".join(parts).replace('"', "'")


def to_dbc(messages: list[dict]) -> str:
    """Every known or found message. A CAN id on two buses appears once: a DBC has no bus column."""
    lines = ['VERSION "AutoCAN automatisch ontcijferd"', "", "NS_ :", "", "BS_:", "", "BU_: AUTOCAN", ""]
    comments: list[str] = []
    ranges: list[str] = []          # signals that apply at more than one selector value (SG_MUL_VAL_)
    done: set[tuple[int, bool]] = set()
    for m in sorted(messages, key=lambda m: (m["bus"], m["x"], m["id"])):
        # a multiplexed field is only written when we know when it applies: its selector field and the values
        by_key = {(f["start"], f["len"], f["order"]): f for f in m["fields"]}
        selector = next((tuple(f["mux_by"]) for f in m["fields"] if f.get("mux_ids") and tuple(f.get("mux_by") or ()) in by_key), None)
        fields = [f for f in m["fields"]
                  if (f["kind"] in EXPORT_KINDS or (f["start"], f["len"], f["order"]) == selector)
                  and (not f.get("mux") or (f.get("mux_ids") and tuple(f.get("mux_by") or ()) == selector))]
        if not fields or (m["id"], m["x"]) in done:
            continue
        done.add((m["id"], m["x"]))
        raw_id = m["id"] | 0x80000000 if m["x"] else m["id"]
        name = _clean(str(m.get("name") or ""), f"MSG_{m['id']:X}")
        lines.append(f"BO_ {raw_id} {name}: {m['dlc']} AUTOCAN")
        used: set[str] = set()
        names = [_signal_name(f, used) for f in fields]
        switch = next((n for f, n in zip(fields, names) if (f["start"], f["len"], f["order"]) == selector), None)
        for f, sig in zip(fields, names):
            values = f.get("mux_ids") if f.get("mux") else None
            mux = f" m{values[0]}" if values else " M" if sig == switch else ""
            if values and len(values) > 1:
                ranges.append(f"SG_MUL_VAL_ {raw_id} {sig} {switch} " + ", ".join(f"{v}-{v}" for v in values) + ";")
            lo, hi = _limits(f)
            unit = str(f.get("unit") or "").replace('"', "")
            lines.append(f' SG_ {sig}{mux} : {f["start"]}|{f["len"]}@{"1" if f["order"] == "little" else "0"}{"-" if f["signed"] else "+"} '
                         f'({_num(f["scale"])},{_num(f["offset"])}) [{_num(lo)}|{_num(hi)}] "{unit}" Vector__XXX')
            comments.append(f'CM_ SG_ {raw_id} {sig} "{_comment(f)}";')
        lines.append("")
    return "\n".join(lines + comments + ranges) + "\n"


def _bix(f: dict) -> int:
    """First bit of the field, counted MSB-first from bit 7 of byte 0 (the way vehicles/fmtdecode.py reads `bix`).

    Big-endian: `start` is the field's MSB. Little-endian (Intel): `start` is its LSB, the MSB sits at start+len-1; a whole-byte
    field (`blsb`) begins at its first byte."""
    if f["order"] == "little":
        if f["start"] % 8 == 0 and f["len"] % 8 == 0:
            return f["start"]
        top = f["start"] + f["len"] - 1
        return (top // 8) * 8 + (7 - top % 8)
    byte, bit = f["start"] // 8, f["start"] % 8
    return byte * 8 + (7 - bit)


def to_obdb(messages: list[dict]) -> dict:
    commands = []
    for m in sorted(messages, key=lambda m: (m["bus"], m["x"], m["id"])):
        signals = []
        used: set[str] = set()
        for f in m["fields"]:
            if f["kind"] not in EXPORT_KINDS or f.get("mux"):
                continue
            sig = _signal_name(f, used)
            lo, hi = _limits(f)
            fmt: dict = {"bix": _bix(f), "len": f["len"], "mul": f["scale"], "add": f["offset"], "min": lo, "max": hi}
            if f.get("unit"):
                fmt["unit"] = f["unit"]
            if f["signed"]:
                fmt["sign"] = True
            if f["order"] == "little" and f["len"] > 8:
                fmt["blsb"] = True
            signals.append({"id": f"AUTOCAN_{m['id']:X}_{sig}", "path": "Automatisch ontcijferd", "name": f.get("meaning_nl") or sig,
                            "fmt": fmt, "kind": f["kind"], "source": f["source"], "confidence": f["confidence"]})
        if signals:
            hdr = f"{m['id']:08X}" if m["x"] else f"{m['id']:03X}"
            commands.append({"hdr": hdr, "bus": m["bus"], "broadcast": True, "freq": round(1 / m["hz"], 3) if m.get("hz") else None,
                             "signals": signals})
    return {"generator": "AutoCAN", "note_nl": OBDB_NOTE, "commands": commands}
