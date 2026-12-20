"""Run conditions of docs/V6.md §3 as plain-Dutch checks for the wizard, plus the ServiceCtx the guard decides on.

`evaluate` describes; `Guard.service_run_problems` decides. Both read the same facts (guard speed/rpm, fresh battery,
adapter transport, noodstop, allow_write, SGW), so what the wizard shows is what the guard enforces."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

MIN_BATTERY_V = 12.0
CRITICAL_WRITE_MIN_BATTERY_V = 12.2     # v7: an owner recipe that writes/unlocks a drive-critical module
ENGINE_OFF_MAX_RPM = 50
ENGINE_RUNNING_MIN_RPM = 400
ACTUATOR_MAX_S = 60
IO_HOLD_MAX_S = 10
SERVICE_MAX_S = 1800
SGW_BLOCKS = ("aanwezig", "waarschijnlijk")
WIRELESS_TRANSPORTS = frozenset({"bluetooth", "ble", "tcp"})
ONBEVESTIGD_NL = "De nummers van dit recept zijn niet bewezen voor jouw auto"


@dataclass(slots=True)
class ServiceCtx:
    human: bool
    wired: bool | None
    battery_v: float | None
    sgw_effective: str | None
    sgw_setting: str | None
    simulation: bool
    run_token_ok: bool
    onbevestigd_ok: bool
    key_file_ok: bool
    critical_ok: bool = False      # v7: the human named the module as rijkritisch for this run (docs/V7.md §3)


def fmt_v(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def engine_rule(recipe: dict) -> str:
    pre = recipe.get("preconditions") if isinstance(recipe.get("preconditions"), dict) else {}
    e = pre.get("engine")
    return e if e in ("uit", "draait", "maakt_niet_uit") else "uit"


def battery_min(recipe: dict, ecu: Any = None) -> float:
    pre = recipe.get("preconditions") if isinstance(recipe.get("preconditions"), dict) else {}
    v = pre.get("battery_min_v")
    ok = not isinstance(v, bool) and isinstance(v, (int, float)) and math.isfinite(v)
    floor = MIN_BATTERY_V
    from .forbidden import needs_critical_confirm
    if needs_critical_confirm(recipe) or (ecu is not None and needs_critical_confirm(recipe, ecu)):
        floor = CRITICAL_WRITE_MIN_BATTERY_V
    return max(floor, float(v)) if ok else floor


def needs_key_file(recipe: dict) -> bool:
    sec = recipe.get("security") if isinstance(recipe.get("security"), dict) else {}
    return bool(sec.get("needs_key_file")) or sec.get("level") is not None or any(
        isinstance(s, dict) and s.get("type") == "security" for s in recipe.get("steps") or [])


def needs_onbevestigd(recipe: dict) -> bool:
    """Unproven ids, or an owner recipe that never ran well once, need the extra confirmation (§3.10)."""
    if recipe.get("confidence") == "onbevestigd":
        return True
    return recipe.get("source") == "eigen" and recipe.get("tested_by_owner") is not True


def time_limit(recipe: dict) -> int:
    cap = ACTUATOR_MAX_S if recipe.get("kind") == "actuator" else SERVICE_MAX_S
    v = recipe.get("max_seconds")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or v <= 0:
        return cap
    return int(min(v, cap))


def adapter_wired(session: Any) -> bool | None:
    try:
        ad = session.conn.connected_adapter()
    except Exception:  # noqa: BLE001 - no adapter = unknown
        return None
    if ad is None:
        return None
    transport = getattr(getattr(ad, "info", None), "transport", None)
    if transport is None:
        return None
    return transport not in WIRELESS_TRANSPORTS


def sgw_state(session: Any) -> tuple[str | None, str | None]:
    try:
        st = session.sgw.status() or {}
    except Exception:  # noqa: BLE001
        return None, None
    return st.get("effective"), st.get("setting")


CRITICAL_NL = "Dit eigen recept schrijft naar of vraagt toegang tot een rijkritische module"


def build_ctx(session: Any, *, human: bool, run_token_ok: bool, onbevestigd_ok: bool, key_file_ok: bool,
              critical_ok: bool = False) -> ServiceCtx:
    eff, setting = sgw_state(session)
    try:
        sim = bool(session._is_simulation())
    except Exception:  # noqa: BLE001
        sim = False
    return ServiceCtx(human=human is True, wired=adapter_wired(session), battery_v=session._battery_v(), sgw_effective=eff,
                      sgw_setting=setting, simulation=sim, run_token_ok=run_token_ok is True,
                      onbevestigd_ok=onbevestigd_ok is True, key_file_ok=key_file_ok is True,
                      critical_ok=critical_ok is True)


def _c(cid: str, label: str, state: str, detail: str) -> dict:
    return {"id": cid, "label_nl": label, "state": state, "detail_nl": detail}


def evaluate(recipe: dict, ecu: dict, session: Any, ctx: ServiceCtx | None = None) -> list[dict]:
    """Every §3 condition as {id, label_nl, state ok|fout|onbekend, detail_nl}."""
    guard = session.guard
    out: list[dict] = []
    speed = guard.known_speed()
    if speed is None:
        out.append(_c("stilstand", "Auto staat stil", "onbekend", "De snelheid is niet gekend. Zet het contact aan; AutoCAN "
                      "start pas als de snelheid gekend en 0 is."))
    elif speed != 0:
        out.append(_c("stilstand", "Auto staat stil", "fout", f"De auto rijdt nu {speed:.0f} km/u."))
    else:
        out.append(_c("stilstand", "Auto staat stil", "ok", "Snelheid 0 km/u."))
    rule = engine_rule(recipe)
    rpm = guard.fresh_rpm()
    if rule == "maakt_niet_uit":
        out.append(_c("motor", "Motor", "ok", "Voor deze functie maakt het niet uit of de motor draait."))
    elif rpm is None:
        out.append(_c("motor", "Motor uit" if rule == "uit" else "Motor draait", "onbekend",
                      "Het toerental is niet gekend. Zet het contact aan zodat AutoCAN het kan lezen."))
    elif rule == "uit":
        ok = rpm <= ENGINE_OFF_MAX_RPM
        out.append(_c("motor", "Motor uit", "ok" if ok else "fout",
                      "Motor staat uit, contact aan." if ok else f"Zet de motor uit (contact aan laten): hij draait nu ({rpm:.0f} toeren)."))
    else:
        ok = rpm >= ENGINE_RUNNING_MIN_RPM
        out.append(_c("motor", "Motor draait", "ok" if ok else "fout",
                      f"Motor draait ({rpm:.0f} toeren)." if ok else "Start de motor en laat hem stationair draaien."))
    vmin = battery_min(recipe, ecu)
    v = ctx.battery_v if ctx is not None else session._battery_v()
    if v is None:
        out.append(_c("accu", f"Accu minstens {fmt_v(vmin)} V", "onbekend", "De spanning van de accu is niet gekend."))
    elif v < vmin:
        out.append(_c("accu", f"Accu minstens {fmt_v(vmin)} V", "fout",
                      f"De accu staat op {fmt_v(v)} V. Hang een acculader aan."))
    else:
        out.append(_c("accu", f"Accu minstens {fmt_v(vmin)} V", "ok", f"Accu {fmt_v(v)} V."))
    wired = ctx.wired if ctx is not None else adapter_wired(session)
    out.append(_c("kabel", "Adapter met kabel", "ok" if wired is True else ("onbekend" if wired is None else "fout"),
                  "Verbonden met een kabel." if wired is True else
                  ("Geen adapter verbonden." if wired is None else
                   "Deze adapter is draadloos. Een service- of actuatortest gebeurt alleen via een kabel.")))
    out.append(_c("noodstop", "Noodstop uit", "fout" if guard.estop else "ok",
                  "De noodstop staat aan. Geef hem eerst zelf vrij." if guard.estop else "Noodstop staat uit."))
    allow = session.settings.get("allow_write") is True
    out.append(_c("schrijven", "Schrijven naar modules aan", "ok" if allow else "fout",
                  "Staat aan voor deze verbinding." if allow else
                  "Zet 'Schrijven naar modules' aan bij Instellingen (gaat vanzelf uit bij een nieuwe verbinding)."))
    eff = ctx.sgw_effective if ctx is not None else sgw_state(session)[0]
    if eff in SGW_BLOCKS:
        out.append(_c("sgw", "Security Gateway laat het toe", "fout",
                      "Deze auto heeft waarschijnlijk een Security Gateway die dit tegenhoudt. Je hebt een bypass-kabel of een "
                      "eigen aftakking nodig; leg dat vast bij Instellingen > Security Gateway."))
    else:
        out.append(_c("sgw", "Security Gateway laat het toe", "ok",
                      {"omzeild": "Omzeild (bypass), zoals jij hebt vastgelegd.", "afwezig": "Geen gateway, zoals jij hebt vastgelegd."}
                      .get(str(eff), "Geen gateway gezien die dit tegenhoudt.")))
    if needs_key_file(recipe):
        ok = ctx is not None and ctx.key_file_ok
        out.append(_c("sleutel", "Eigen sleutelbestand", "ok" if ok else "fout",
                      "Jouw goedgekeurde sleutelbestand is klaar." if ok else
                      "Hiervoor is jouw eigen sleutelbestand nodig, of een extern toestel."))
    from .forbidden import needs_critical_confirm
    if needs_critical_confirm(recipe) or needs_critical_confirm(recipe, ecu):
        out.append(_c("rijkritisch", "Rijkritische module bevestigen", "onbekend",
                      CRITICAL_NL + ". Je bevestigt bij de start apart dat je weet dat deze module rijkritisch is, door haar "
                      "naam te kiezen. Eerst komt er een back-up; daarna leest AutoCAN terug."))
    if needs_onbevestigd(recipe):
        out.append(_c("onbevestigd", "Nummers bevestigen", "onbekend",
                      ONBEVESTIGD_NL + ". Je moet dat bij de start uitdrukkelijk aanvinken."))
    else:
        out.append(_c("onbevestigd", "Nummers bevestigd", "ok", "De nummers van dit recept hebben een bron of liepen al goed."))
    return out
