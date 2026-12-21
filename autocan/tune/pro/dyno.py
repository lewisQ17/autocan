"""Pro virtual dyno + dyno-sheet import/overlay (docs/V4.md, pro area "dyno").

Builds on the ideas of extras/dyno.py (not edited; its pure helpers are imported) and adds:
* a pull analysis straight from a Tunen datalog (`Log`), with road grade, SAE J1349 / DIN 70020 atmospheric correction and the
  gears AutoCAN can see in the rpm/speed ratio;
* a coast-down fit of rolling resistance and drag area (CdA) from a log, so the estimate does not rest on typical values only;
* import of a dyno sheet from a CSV (generic header matching; Dynojet / Mainline / MAHA exports are NOT publicly documented, so no
  vendor-specific parser is claimed) and an overlay of that sheet with the virtual curve from a log.
Everything remains an ESTIMATE ("Schatting, geen meting"); the word "hoog" is never used for quality. Nothing is tested on a real car.

Atmospheric correction (sources in docs/research/tune-pro-bronnen.md; the formulas were taken from secondary sources because the
standards themselves are paywalled, so they are labelled as such):
* SAE J1349 (1990 form, naturally aspirated petrol): CF = 1.18 * (99 / Pd) * sqrt((T + 273) / 298) - 0.18, Pd = dry air pressure in
  kPa (total minus vapour pressure), T in degC. Reference 99 kPa dry, 25 degC.
* DIN 70020: CF = (1013 / p) * sqrt((273 + T) / 293), p = total pressure in mbar. Reference 1013 mbar, 20 degC.
Water vapour pressure uses the Magnus formula (Alduchov & Eskridge 1996, public). Corrections are meant for naturally aspirated engines;
a turbocharged engine with boost control often does not follow them, which the result states.
"""
from __future__ import annotations

from ...i18n import t as _t
import csv
import io
import math
import re
import statistics
import time
from pathlib import Path
from typing import Any, Callable

from ...extras import dyno as xd
from ...extras.common import JsonStore, new_id, nl
from ...session.errors import BadRequest, NotFound
from ..datalog import Log

G = xd.G
RHO0 = xd.RHO
KW_PER_PK = xd.KW_PER_PK
W_PER_HP = 745.699872          # mechanical horsepower (bhp / hp) in W (exact definition: 550 ft*lbf/s)
LBFT_NM = 1.3558179483314004   # 1 lbf*ft in N*m (exact from the definitions of lbf and ft)
STANDARDS = ("none", "j1349", "din70020")
MAX_SHEETS = 40
MAX_RUNS = 40
MAX_SHEET_BYTES = 2 * 1024 * 1024
RPM_BIN = xd.RPM_BIN
FORBIDDEN_NOTE = "Een virtuele dyno is geen meting: vergelijk alleen met je eigen runs of een echte rollenbank-printout."


# ---------------------------------------------------------------- atmospheric correction
def vapor_pressure_kpa(t_c: float, rh_pct: float) -> float:
    """Partial water-vapour pressure (Magnus formula, 0.61094 kPa * exp(17.625 T / (T + 243.04)))."""
    es = 0.61094 * math.exp(17.625 * t_c / (t_c + 243.04))
    return max(0.0, min(100.0, rh_pct)) / 100.0 * es


def correction_factor(std: str, t_c: float, p_kpa: float, rh_pct: float = 0.0) -> dict:
    """Atmospheric correction factor and warnings. Raises BadRequest for an unknown standard or a nonsense input."""
    if std not in STANDARDS:
        raise BadRequest("Onbekende norm. Kies: " + ", ".join(STANDARDS) + ".")
    if std == "none":
        return {"std": "none", "cf": 1.0, "warnings_nl": []}
    if not (-40 <= t_c <= 60) or not (60 <= p_kpa <= 115) or not (0 <= rh_pct <= 100):
        raise BadRequest(_t("Luchttemperatuur (-40..60 °C), luchtdruk (60..115 kPa) en vochtigheid (0..100 %) moeten geloofwaardig zijn."))
    warn: list[str] = []
    if std == "j1349":
        pd = p_kpa - vapor_pressure_kpa(t_c, rh_pct)
        cf = 1.18 * (99.0 / pd) * math.sqrt((t_c + 273.0) / 298.0) - 0.18
    else:
        cf = (1013.0 / (p_kpa * 10.0)) * math.sqrt((273.0 + t_c) / 293.0)
    if not 0.9 <= cf <= 1.15:
        warn.append("De correctiefactor ligt buiten 0,90-1,15: de norm is daar niet voor bedoeld. Gebruik de ongecorrigeerde waarde.")
    warn.append("Correctienormen zijn voor atmosferische motoren. Een turbomotor die boost regelt volgt ze meestal niet: "
                "vergelijk dan alleen runs op dezelfde dag en temperatuur.")
    return {"std": std, "cf": round(cf, 4), "warnings_nl": warn}


# ---------------------------------------------------------------- samples from a log
def samples_from_log(log: Log) -> list[tuple]:
    """(t, kmh, rpm|None, pedal|None) from a Tunen log. Speed must exist; the throttle plate is never used as pedal."""
    spd = log.col("speed")
    if spd is None:
        raise BadRequest(_t("Dit log heeft geen snelheid: een virtuele dyno kan niet rekenen."))
    rpm, ped = log.col("rpm"), log.col("pedal")
    out = []
    t0 = log.t[0] if log.t else 0.0
    for i, t in enumerate(log.t):
        if spd[i] is None:
            continue
        out.append((t - t0, float(spd[i]), rpm[i] if rpm else None, ped[i] if ped else None))
    return out


def clean_params(body: dict) -> dict:
    p = xd.clean_params(body)
    g = body.get("grade_pct")
    if g is not None:
        if isinstance(g, bool) or not isinstance(g, (int, float)) or not -15 <= float(g) <= 15:
            raise BadRequest(_t("De helling moet tussen -15 en 15 % liggen."))
        p["grade_pct"] = float(g)
    return p


def gear_table(samples: list[tuple], min_n: int = 15) -> list[dict]:
    """Ratios rpm/kmh that occur often = gears AutoCAN can see (highest ratio = lowest gear). An estimate, not a gearbox table."""
    ratios = sorted(r / v for _t, v, r, _p in samples if r and r > 800 and v > 15)
    clusters: list[list[float]] = []
    for x in ratios:
        if clusters and x <= clusters[-1][0] * 1.04:
            clusters[-1].append(x)
        else:
            clusters.append([x])
    big = [c for c in clusters if len(c) >= min_n]
    big.sort(key=lambda c: -statistics.median(c))
    return [{"gear": i + 1, "rpm_per_kmh": round(statistics.median(c), 2), "n": len(c)} for i, c in enumerate(big)]


# ---------------------------------------------------------------- pull analysis
def analyze_samples(samples: list[tuple], params: dict, env: dict | None = None, std: str = "none", source: str = "log") -> dict:
    """Best pull -> estimate with optional atmospheric correction. `env` = {t_c, p_kpa, rh_pct}."""
    s = sorted((x for x in samples if x[1] is not None and x[0] is not None), key=lambda x: x[0])
    s = [x for i, x in enumerate(s) if i == 0 or x[0] > s[i - 1][0]]
    if len(s) < xd.MIN_SAMPLES:
        raise BadRequest(_t("Te weinig metingen om iets uit te rekenen."))
    acc = xd._accels(s)
    runs = xd._runs(s, acc)
    if not runs:
        raise BadRequest(_t("Geen bruikbare optrekrun gevonden: minstens 3 seconden vol optrekken boven 20 km/u in één versnelling."))
    run = max(runs, key=lambda r: (max((s[i][2] or 0) for i in r) - min((s[i][2] or 0) for i in r)))
    if s[run[-1]][0] - s[run[0]][0] > 4.0:      # the smoothing window is one-sided at both ends of a pull: drop 0.5 s there
        t0, t1 = s[run[0]][0] + 0.5, s[run[-1]][0] - 0.5
        run = [i for i in run if t0 <= s[i][0] <= t1]
    m = params["weight_kg"] + params.get("extra_kg", 0.0)
    m_eff = m * (1.0 + params["rot"])
    slope = math.sin(math.atan(params.get("grade_pct", 0.0) / 100.0))
    if std != "none" and not env:
        raise BadRequest(_t("Geef luchttemperatuur, luchtdruk en vochtigheid voor een correctie."))
    corr = correction_factor(std, **env) if std != "none" else {"std": "none", "cf": 1.0, "warnings_nl": []}
    cf = corr["cf"]
    pts = []
    for i in run:
        t, kmh, rpm, _ped = s[i]
        v = kmh / 3.6
        force = m_eff * acc[i] + 0.5 * RHO0 * params["cda_m2"] * v * v + params["crr"] * m * G * math.cos(math.atan(params.get("grade_pct", 0.0) / 100.0)) + m * G * slope
        pw = max(0.0, force * v)
        pe = pw / (1.0 - params["drivetrain_loss"])
        pts.append({"kmh": kmh, "rpm": rpm, "kw_wheel": pw / 1000, "kw_engine": pe / 1000,
                    "nm": (pe / (2 * math.pi * rpm / 60)) if rpm and rpm > 300 else None})
    bins: dict[int, list[dict]] = {}
    for p in pts:
        if p["rpm"] is not None:
            bins.setdefault(int(round(p["rpm"] / RPM_BIN)) * RPM_BIN, []).append(p)
    curve = []
    for r in sorted(bins):
        b = bins[r]
        if len(b) < 3:
            continue
        kw_e = statistics.median(x["kw_engine"] for x in b)
        kw_w = statistics.median(x["kw_wheel"] for x in b)
        nms = [x["nm"] for x in b if x["nm"] is not None]
        nm = statistics.median(nms) if nms else None
        curve.append({"rpm": r, "kw_wheel": round(kw_w, 1), "kw_engine": round(kw_e, 1), "nm": round(nm, 0) if nm else None,
                      "kw_wheel_corr": round(kw_w * cf, 1), "kw_engine_corr": round(kw_e * cf, 1),
                      "nm_corr": round(nm * cf, 0) if nm else None, "n": len(b)})
    if not curve:
        raise BadRequest(_t("Het toerental ontbrak of kwam te weinig binnen: geen curve per toerental mogelijk."))
    pk = max(curve, key=lambda c: c["kw_engine_corr"])
    dur = s[run[-1]][0] - s[run[0]][0]
    hz = (len(run) - 1) / dur if dur > 0 else 0.0
    has_pedal = sum(1 for i in run if s[i][3] is not None) >= max(1, len(run) // 2)
    warns = list(corr["warnings_nl"])
    if not has_pedal:
        warns.append("De gaspedaalstand was niet bekend: we weten niet zeker of je vol gas gaf.")
    if hz < 4:
        warns.append(f"Slechts {nl(hz, 1)} metingen per seconde: de uitkomst is grof.")
    if "grade_pct" not in params:
        warns.append("Helling niet opgegeven (0 % aangenomen). Doe de run in twee richtingen en middel ze (average_runs).")
    gears = gear_table(s)
    rpmv = [s[i][2] for i in run if s[i][2] is not None and s[i][1] > 5]
    ratio = statistics.median(r / s[i][1] for i in run if s[i][2] is not None and s[i][1] > 5) if rpmv else None
    gear = next((g["gear"] for g in gears if ratio and abs(g["rpm_per_kmh"] - ratio) / ratio < 0.05), None)
    quality = "redelijk" if (hz >= 8 and len(run) >= 25 and has_pedal) else ("matig" if hz >= 4 else "laag")
    return {"curve": curve, "peak": {"kw_engine": pk["kw_engine"], "kw_engine_corr": pk["kw_engine_corr"],
                                     "pk_corr": round(pk["kw_engine_corr"] / KW_PER_PK, 0), "rpm": pk["rpm"],
                                     "nm_peak_corr": max((c["nm_corr"] for c in curve if c["nm_corr"]), default=None)},
            "correction": {"std": corr["std"], "cf": cf, "env": env if std != "none" else None},
            "gear": gear, "gears_seen": gears, "quality": quality, "warnings_nl": warns, "samples": len(run),
            "duration_s": round(dur, 1), "hz": round(hz, 1), "source": source,
            "params": {k: v for k, v in params.items() if k != "assumed"}, "assumed": params.get("assumed", []),
            "label_nl": "Schatting, geen meting", "note_nl": FORBIDDEN_NOTE}


def analyze_log(log: Log, params: dict, env: dict | None = None, std: str = "none") -> dict:
    return analyze_samples(samples_from_log(log), params, env, std, source=f"log:{log.id}")


def average_runs(a: dict, b: dict) -> dict:
    """Mean of two runs (ideally opposite directions: wind and slope largely cancel). Only bins present in both."""
    ca_, cb_ = a.get("correction") or {}, b.get("correction") or {}
    mixed = ca_.get("std") != cb_.get("std")
    ba = {c["rpm"]: c for c in a["curve"]}
    out = []
    for c in b["curve"]:
        o = ba.get(c["rpm"])
        if o is None:
            continue
        row = {"rpm": c["rpm"], "n": o["n"] + c["n"]}
        for k in ("kw_wheel", "kw_engine", "nm", "kw_wheel_corr", "kw_engine_corr", "nm_corr"):
            row[k] = round((o[k] + c[k]) / 2, 1) if o[k] is not None and c[k] is not None else None
        out.append(row)
    if not out:
        raise BadRequest(_t("De twee runs hebben geen gedeeld toerentalbereik."))
    pk = max(out, key=lambda c: c["kw_engine_corr"])
    spread = abs(a["peak"]["kw_engine_corr"] - b["peak"]["kw_engine_corr"]) / max(pk["kw_engine_corr"], 1e-9)
    w = (["De twee runs gebruiken een verschillende correctienorm; de gemiddelde gecorrigeerde waarden zijn niet goed vergelijkbaar."]
         if mixed else []) + [f"De pieken van de twee runs verschillen {nl(spread * 100, 0, '%')}."] + (
        ["Dat is veel: wind, helling of een afwijkende run speelt mee."] if spread > 0.08 else [])
    return {**a, "curve": out, "peak": {"kw_engine": pk["kw_engine"], "kw_engine_corr": pk["kw_engine_corr"], "rpm": pk["rpm"],
                                        "pk_corr": round(pk["kw_engine_corr"] / KW_PER_PK, 0),
                                        "nm_peak_corr": max((c["nm_corr"] for c in out if c["nm_corr"]), default=None)},
            "warnings_nl": w + a["warnings_nl"], "source": "gemiddelde van 2 runs", "spread": round(spread, 3)}


# ---------------------------------------------------------------- coast-down fit
def fit_road_load(samples: list[tuple], weight_kg: float, rot: float = 0.04, extra_kg: float = 0.0) -> dict:
    """Fit m_eff * a = -(F0 + F2 v^2) over coasting samples (pedal released or unknown with deceleration, 20-160 km/h).
    F0 = Crr * m * g, F2 = 0.5 * rho * CdA. Valid for coasting in NEUTRAL: engine braking in gear inflates F0 (then it is an upper
    bound). Returns crr, cda_m2 or raises BadRequest."""
    s = sorted(((t, v, r, p) for t, v, r, p in samples if v is not None), key=lambda x: x[0])
    acc = xd._accels(s)
    # Many pedals do not read 0 when released (PID 0x49 commonly rests near 15 %): take the lowest value as released, if it is plausible.
    rest = min((x[3] for x in s if x[3] is not None), default=0.0)
    released = (rest if rest <= 25.0 else 0.0) + 2.0
    pts = [(s[i][1] / 3.6, acc[i]) for i in range(len(s))
           if acc[i] is not None and acc[i] < -0.05 and 20 <= s[i][1] <= 160 and (s[i][3] is None or s[i][3] <= released)]
    if len(pts) < 10 or (max(p[0] for p in pts) - min(p[0] for p in pts)) * 3.6 < 30:
        raise BadRequest(_t("Te weinig uitrolmetingen: rol in neutraal uit van minstens 30 km/u verschil (bv. 120 naar 60), vlakke weg."))
    m = weight_kg + extra_kg
    m_eff = m * (1.0 + rot)
    # least squares of y = m_eff * (-a) on [1, v^2]
    xs = [(1.0, v * v) for v, _ in pts]
    ys = [-m_eff * a for _, a in pts]
    s11 = sum(x[0] * x[0] for x in xs); s12 = sum(x[0] * x[1] for x in xs); s22 = sum(x[1] * x[1] for x in xs)
    b1 = sum(x[0] * y for x, y in zip(xs, ys)); b2 = sum(x[1] * y for x, y in zip(xs, ys))
    det = s11 * s22 - s12 * s12
    if abs(det) < 1e-9:
        raise BadRequest(_t("De uitrolmetingen bevatten te weinig verschil in snelheid."))
    f0 = (b1 * s22 - b2 * s12) / det
    f2 = (s11 * b2 - s12 * b1) / det
    if f0 <= 0 or f2 <= 0:
        raise BadRequest(_t("De uitrolfit gaf een onmogelijke uitkomst (negatieve weerstand): helling of wind speelt mee. Probeer in twee richtingen."))
    crr, cda = f0 / (m * G), f2 / (0.5 * RHO0)
    warns = ["Alleen geldig bij uitrollen in neutraal op een vlakke weg; motorrem in een versnelling maakt de rolweerstand te hoog."]
    if not (0.004 <= crr <= 0.03 and 0.2 <= cda <= 1.5):
        warns.append("De uitkomst ligt buiten de gebruikelijke bereiken: gebruik hem niet zonder tweede meting.")
    return {"crr": round(crr, 4), "cda_m2": round(cda, 3), "points": len(pts), "warnings_nl": warns, "label_nl": "Schatting uit uitrollen"}


# ---------------------------------------------------------------- dyno sheet import
_SYN = {
    "rpm": ("rpm", "toeren", "toerental", "tpm", "drehzahl", "u/min", "1/min", "enginespeed", "enginerpm", "motorrpm", "motorspeed"),
    "power": ("power", "vermogen", "leistung", "kw", "hp", "ps", "pk", "bhp", "whp", "wheelpower", "enginepower", "powerkw", "powerhp"),
    "torque": ("torque", "koppel", "drehmoment", "nm", "tq", "lbft", "torquenm"),
    "afr": ("afr", "lambda", "a/f", "airfuel"),
}
_UNIT_W = (("kw", 1000.0), ("ps", 735.49875), ("pk", 735.49875), ("whp", W_PER_HP), ("bhp", W_PER_HP), ("hp", W_PER_HP), ("w", 1.0))


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9/]", "", h.lower())


def _field_of(header: str) -> str | None:
    n = _norm(header)
    base = re.sub(r"\(.*?\)|\[.*?\]", "", header.lower())
    nb = _norm(base)
    for f, syn in _SYN.items():
        if nb in syn or n in syn:
            return f
    for f, syn in _SYN.items():
        if any(nb.startswith(x) and len(x) >= 4 for x in syn):
            return f
    return None


def _power_unit(header: str) -> float | None:
    h = header.lower()
    m = re.search(r"[\(\[]\s*([a-z]+)\s*[\)\]]", h)
    token = m.group(1) if m else _norm(h)
    for u, w in _UNIT_W:
        if token == u:
            return w
    return None


def _torque_unit(header: str) -> float | None:
    h = _norm(header)
    if "lbft" in h or "ftlb" in h or "lb-ft" in header.lower() or "lbf" in h:
        return LBFT_NM
    if "nm" in h or re.search(r"[\(\[]\s*n\.?m\s*[\)\]]", header.lower()):
        return 1.0
    return None


def _to_float(s: str, comma: bool) -> float | None:
    s = s.strip().strip('"')
    if not s:
        return None
    if comma:
        s = s.replace(".", "").replace(",", ".") if s.count(",") == 1 and "." in s else s.replace(",", ".")
    try:
        v = float(s)
    except ValueError:
        return None
    return v if math.isfinite(v) else None


def parse_sheet(data: bytes, filename: str = "", mapping: dict | None = None, units: dict | None = None) -> dict:
    """Generic dyno CSV -> {rpm[], power_kw[], torque_nm[], afr[]|None, ...}. `mapping` {field: header}, `units` {power: 'kW|PS|hp', torque: 'Nm|lbft'}.
    Units are taken from the header or from `units`; a power column without a known unit is refused (never guessed)."""
    if len(data) > MAX_SHEET_BYTES:
        raise BadRequest(_t("Het bestand is te groot (maximaal 2 MB)."))
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if len(lines) < 3:
        raise BadRequest(_t("Het bestand heeft te weinig regels voor een dynografiek."))
    probe = "\n".join(lines[:20])
    plines = probe.splitlines()

    def _consistency(d: str) -> tuple[int, int]:
        cnt = [ln.count(d) for ln in plines]
        mode = max(set(cnt), key=cnt.count)
        return (cnt.count(mode) if mode else 0, mode)

    delim = max((";", "\t", ","), key=_consistency)
    if probe.count(delim) == 0:
        raise BadRequest(_t("Geen kolommen herkend: gebruik een CSV met puntkomma, komma of tab."))
    rows = list(csv.reader(io.StringIO("\n".join(lines)), delimiter=delim))
    comma = delim != ","
    hi = next((i for i, r in enumerate(rows) if sum(1 for c in r if c.strip() and _to_float(c, comma) is None) >= 2), None)
    if hi is None:
        raise BadRequest(_t("Geen kopregel gevonden."))
    header = [c.strip() for c in rows[hi]]
    col: dict[str, int] = {}
    for fld, h in (mapping or {}).items():
        if fld in _SYN and h in header:
            col[fld] = header.index(h)
    for i, h in enumerate(header):
        f = _field_of(h)
        if f and f not in col and not (mapping and f in mapping):
            col[f] = i
    if "rpm" not in col or ("power" not in col and "torque" not in col):
        raise BadRequest(_t("Ik herken geen toerental- en vermogens-/koppelkolom. Koppel de kolommen zelf (mapping)."))
    notes: list[str] = []
    pw_unit = tq_unit = None
    if "power" in col:
        uname = (units or {}).get("power")
        pw_unit = {"kw": 1000.0, "ps": 735.49875, "pk": 735.49875, "hp": W_PER_HP, "bhp": W_PER_HP, "whp": W_PER_HP}.get(str(uname).lower()) if uname else _power_unit(header[col["power"]])
        if pw_unit is None:
            raise BadRequest(_t("De eenheid van het vermogen is niet te zien (kW, pk/PS of hp?). Geef die op: ik raad niet."))
    if "torque" in col:
        uname = (units or {}).get("torque")
        tq_unit = {"nm": 1.0, "lbft": LBFT_NM}.get(str(uname).lower().replace("-", "")) if uname else _torque_unit(header[col["torque"]])
        if tq_unit is None:
            raise BadRequest(_t("De eenheid van het koppel is niet te zien (Nm of lb-ft?). Geef die op."))
    rpm, pw, tq, afr = [], [], [], []
    for r in rows[hi + 1:]:
        if len(r) <= max(col.values()):
            continue
        x = _to_float(r[col["rpm"]], comma)
        if x is None or not 200 <= x <= 20000:
            continue
        p = _to_float(r[col["power"]], comma) if "power" in col else None
        t = _to_float(r[col["torque"]], comma) if "torque" in col else None
        a = _to_float(r[col["afr"]], comma) if "afr" in col else None
        if p is None and t is None:
            continue
        rpm.append(x)
        pw.append(p * pw_unit / 1000.0 if p is not None else None)
        tq.append(t * tq_unit if t is not None else None)
        afr.append(a)
    if len(rpm) < 5:
        raise BadRequest(_t("Te weinig bruikbare metingen (minstens 5 regels met toerental en vermogen/koppel)."))
    # keep the longest rising run when the file holds more than one pull (rpm falls between them)
    runs, cur = [], [0]
    for i in range(1, len(rpm)):
        if rpm[i] >= rpm[i - 1] - 50:
            cur.append(i)
        else:
            runs.append(cur); cur = [i]
    runs.append(cur)
    best = max(runs, key=len)
    if len(runs) > 1:
        notes.append(f"{len(runs)} trekken in het bestand; de langste ({len(best)} punten) is gebruikt.")
    idx = best
    rpm = [rpm[i] for i in idx]; pw = [pw[i] for i in idx]; tq = [tq[i] for i in idx]; afr = [afr[i] for i in idx]
    if all(p is None for p in pw):
        pw = [(t * 2 * math.pi * r / 60.0 / 1000.0) if t is not None else None for t, r in zip(tq, rpm)]
        notes.append("Vermogen is berekend uit koppel en toerental (P = T x omega).")
    if all(t is None for t in tq):
        tq = [(p * 1000.0 / (2 * math.pi * r / 60.0)) if p is not None else None for p, r in zip(pw, rpm)]
        notes.append("Koppel is berekend uit vermogen en toerental.")
    pk = max((p for p in pw if p is not None), default=0.0)
    return {"name": Path(filename).stem[:60] or "dynoblad", "rpm": rpm, "power_kw": pw, "torque_nm": tq,
            "afr": afr if any(a is not None for a in afr) else None, "points": len(rpm), "peak_kw": round(pk, 1),
            "peak_pk": round(pk / KW_PER_PK, 0), "columns": {k: header[v] for k, v in col.items()}, "notes_nl": notes,
            "basis": "onbekend", "std": "onbekend",
            "vendor_nl": "Algemene CSV-import: de bestandsformaten van Dynojet, Mainline en MAHA zijn niet openbaar gedocumenteerd; er is geen merk-specifieke inlezer."}


# ---------------------------------------------------------------- overlay
def _interp(xs: list[float], ys: list[float | None], x: float) -> float | None:
    pts = [(a, b) for a, b in zip(xs, ys) if b is not None]
    if len(pts) < 2 or x < pts[0][0] or x > pts[-1][0]:
        return None
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if x0 <= x <= x1:
            return y0 if x1 == x0 else y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return None


def overlay(sheet: dict, run: dict, basis: str | None = None, corrected: bool = True, step: int = 250) -> dict:
    """Compare a dyno sheet with a virtual curve. `basis` 'wiel' or 'motor' says what the sheet measured (required when unknown)."""
    basis = basis or sheet.get("basis")
    if basis not in ("wiel", "motor"):
        raise BadRequest(_t("Geef op of het dynoblad wielvermogen of motorvermogen toont ('wiel' of 'motor'): anders vergelijken we appels met peren."))
    k = ("kw_wheel" if basis == "wiel" else "kw_engine") + ("_corr" if corrected else "")
    kn = "nm_corr" if corrected else "nm"
    rr = [c["rpm"] for c in run["curve"]]
    lo = max(min(sheet["rpm"]), min(rr)); hi = min(max(sheet["rpm"]), max(rr))
    if hi - lo < 500:
        raise BadRequest(_t("Het dynoblad en de virtuele run overlappen minder dan 500 tpm: niet te vergelijken."))
    rows = []
    r = int(math.ceil(lo / step) * step)
    while r <= hi:
        a = _interp(sheet["rpm"], sheet["power_kw"], r)
        b = _interp(rr, [c[k] for c in run["curve"]], r)
        ta = _interp(sheet["rpm"], sheet["torque_nm"], r)
        tb = _interp(rr, [c[kn] for c in run["curve"]], r)
        if a is not None and b is not None and a > 0:
            rows.append({"rpm": r, "sheet_kw": round(a, 1), "virtual_kw": round(b, 1), "delta_pct": round((b - a) / a * 100, 1),
                         "sheet_nm": round(ta, 0) if ta is not None else None, "virtual_nm": round(tb, 0) if tb is not None else None})
        r += step
    if not rows:
        raise BadRequest(_t("Geen gedeelde punten gevonden."))
    mean = statistics.mean(x["delta_pct"] for x in rows)
    warns = []
    if sheet.get("std") in (None, "onbekend") and corrected:
        warns.append("De correctienorm van het dynoblad is onbekend: een verschil kan ook uit een andere correctie komen.")
    if abs(mean) > 15:
        warns.append("Gemiddeld meer dan 15 % verschil: controleer gewicht, aandrijfverlies en of het blad wiel- of motorvermogen is.")
    return {"rows": rows, "mean_delta_pct": round(mean, 1), "basis": basis, "corrected": corrected,
            "scale_hint": round(1 / (1 + mean / 100), 3) if mean > -90 else None, "warnings_nl": warns,
            "text_nl": (f"Gemiddeld ligt de virtuele curve {nl(abs(mean), 1, '%')} {'boven' if mean > 0 else 'onder'} het dynoblad. "
                        "Dat zegt iets over de aannames (gewicht, verlies), niet over wie 'gelijk' heeft; de rollenbank blijft de meting."),
            "label_nl": "Schatting naast een meting"}


# ---------------------------------------------------------------- storage
class ProDynoStore:
    """Sheets and saved virtual runs under <home>/tune/pro/ (curves only, no raw logs)."""

    def __init__(self, home: Path, clock: Callable[[], float] = time.time):
        self._clock = clock
        d = Path(home) / "tune" / "pro"
        self._sheets = JsonStore(d / "dyno_sheets.json", lambda: {"version": 1, "items": []})
        self._runs = JsonStore(d / "dyno_runs.json", lambda: {"version": 1, "items": []})
        for st in (self._sheets, self._runs):
            if not isinstance(st.data, dict) or not isinstance(st.data.get("items"), list):
                st.data = {"version": 1, "items": []}

    @staticmethod
    def _find(st: JsonStore, i: str) -> dict:
        for x in st.data["items"]:
            if x["id"] == i:
                return x
        raise NotFound(_t("Dit item bestaat niet (meer)."))

    def add_sheet(self, sheet: dict, name: str | None = None, basis: str | None = None, std: str | None = None) -> dict:
        if basis not in (None, "wiel", "motor") or std not in (None, "onbekend", *STANDARDS):
            raise BadRequest("basis is 'wiel' of 'motor'; norm is een van " + ", ".join(STANDARDS) + ".")
        rec = {**sheet, "id": new_id(), "t": self._clock()}
        if name:
            rec["name"] = name[:60]
        if basis:
            rec["basis"] = basis
        if std:
            rec["std"] = std
        self._sheets.data["items"].append(rec)
        del self._sheets.data["items"][:-MAX_SHEETS]
        self._sheets.save()
        return rec

    def sheet(self, i: str) -> dict:
        return self._find(self._sheets, i)

    def sheets(self) -> list[dict]:
        return [{k: v for k, v in s.items() if k not in ("rpm", "power_kw", "torque_nm", "afr")} for s in self._sheets.data["items"]]

    def delete_sheet(self, i: str) -> None:
        self._find(self._sheets, i)
        self._sheets.data["items"] = [x for x in self._sheets.data["items"] if x["id"] != i]
        self._sheets.save()

    def add_run(self, run: dict, name: str = "") -> dict:
        rec = {**run, "id": new_id(), "t": self._clock(), "name": name[:60]}
        self._runs.data["items"].append(rec)
        del self._runs.data["items"][:-MAX_RUNS]
        self._runs.save()
        return rec

    def run(self, i: str) -> dict:
        return self._find(self._runs, i)

    def runs(self) -> list[dict]:
        return [{"id": r["id"], "t": r["t"], "name": r.get("name", ""), "peak": r["peak"], "quality": r["quality"],
                 "source": r["source"]} for r in self._runs.data["items"]]

    def delete_run(self, i: str) -> None:
        self._find(self._runs, i)
        self._runs.data["items"] = [x for x in self._runs.data["items"] if x["id"] != i]
        self._runs.save()
