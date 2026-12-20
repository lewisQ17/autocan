"""Behaviours of cheap ELM327 clones, selectable on the ELM emulator, so the adapter doctor can be tested. Simulation only.

What the research says (docs/research/wishes.md section 2.3, facts only from there):
- many "v2.1" adapters support only "about half" of the real ELM327 command set; unknown AT commands answer `?`
  (FORScan forum, https://forum.forscan.org/viewtopic.php?p=5601, via search summary; page itself not verified);
- some clones freeze on big answers, reported for Bluetooth adapters only (same source);
- power use / dropping out is reported for v1.5/v2.1 Bluetooth adapters (same source);
- a fake opened by CNX Software reports itself as ELM v2.1 with firmware "TDA99 V0.34.0628C", is "extremely buggy and
  certainly not feature-complete for an ELM v2.1 device" (https://www.cnx-software.com/2022/08/27/beware-of-fake-elm327-obd-ii-bluetooth-adapters/).
The sources do NOT list which commands are missing, which command shows the TDA99 string, how big an answer must be to
freeze a clone, or after how long one drops out. Those details below are SIMULATION CHOICES: pick the profile that
exercises the doctor path you need; do not read the choices as facts about any real adapter.

Profiles (key -> what happens):
    echt             the genuine behaviour (the emulator's default)
    kloon_halve_set  says "ELM327 v2.1" but answers `?` to about half of the AT commands (the ones listed in
                     MISSING_HALF below: flow control, receive filters, timeout, monitor, ...)
    kloon_tda99      like kloon_halve_set, AT@1 answers "TDA99 V0.34.0628C", every command takes ~0.12 s longer
    kloon_bevriest   like kloon_halve_set, and goes completely silent (no echo, no prompt, until the connection is
                     closed) after the first multi-frame answer of 20 bytes or more (e.g. the VIN)
    kloon_valt_weg   like kloon_halve_set, and closes the connection by itself after 30 commands
    kloon_kapt_af    like kloon_halve_set, but a multi-frame answer of 20 bytes or more is cut off after its first frame
                     (the clone never sends the flow control, so the rest never comes); the adapter itself keeps answering
    echt_v23         a genuine adapter that reports itself as ELM327 v2.3 (what a real Elm Electronics chip reports today),
                     so the doctor can show the "no signs of a clone" verdict next to the unsure one for v2.1
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# AT commands (without the "AT") the "half set" clones answer with `?`. A simulation choice, see above.
MISSING_HALF = (
    r"CAF[01]", r"CFC[01]", r"FCSH.*", r"FCSD.*", r"FCSM.*", r"CRA.*", r"CF.*", r"CM.*", r"CP.*", r"ST.*",
    r"AT[012]", r"PB.*", r"AMC", r"IGN", r"CS", r"MA", r"D[01]", r"SS", r"LP", r"WS", r"@1", r"FE", r"BI", r"PC", r"RD",
)


@dataclass(frozen=True)
class CloneProfile:
    key: str
    label_nl: str
    description_nl: str
    banner: str = "ELM327 v2.1"                       # answer to ATZ (after the blank line) and ATI
    device_description: str | None = None             # answer to AT@1 (None = the emulator's usual text)
    missing: tuple[str, ...] = ()                     # regexes (fullmatch) of AT commands that answer `?`
    freeze_total_bytes: int | None = None             # go silent after a multi-frame answer this long (or longer)
    truncate_total_bytes: int | None = None           # cut a multi-frame answer this long (or longer) after its first frame
    drop_after_commands: int | None = None            # close the connection after this many commands
    extra_latency_s: float = 0.0                      # added to every command
    _compiled: tuple = field(default=(), repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_compiled", tuple(re.compile(p) for p in self.missing))

    def is_missing(self, at_command: str) -> bool:
        """`at_command` = the command after "AT", upper case, no spaces (e.g. "CAF0")."""
        return any(p.fullmatch(at_command) for p in self._compiled)

    @property
    def genuine(self) -> bool:
        return not (self.missing or self.freeze_total_bytes or self.truncate_total_bytes or self.drop_after_commands or self.extra_latency_s
                    or self.device_description)


_HALF = dict(missing=MISSING_HALF)
_HALF_WITH_AT1 = dict(missing=tuple(p for p in MISSING_HALF if p != "@1"))      # AT@1 works on the TDA99 profile
PROFILES: dict[str, CloneProfile] = {p.key: p for p in (
    CloneProfile("echt", "Echte ELM327", "Antwoordt zoals de ELM327-beschrijving van Elm Electronics."),
    CloneProfile("echt_v23", "Echte ELM327 v2.3", "Als 'echt', maar meldt zich als ELM327 v2.3.", banner="ELM327 v2.3"),
    CloneProfile("kloon_halve_set", "Kloon met halve commandoset",
                 "Meldt zich als ELM327 v2.1 maar kent ongeveer de helft van de commando's niet (antwoord ?).", **_HALF),
    CloneProfile("kloon_tda99", "Kloon TDA99 (traag en onvolledig)",
                 "Meldt ELM327 v2.1, maar AT@1 toont firmware TDA99 V0.34.0628C; mist commando's en is traag.",
                 device_description="TDA99 V0.34.0628C", extra_latency_s=0.12, **_HALF_WITH_AT1),
    CloneProfile("kloon_bevriest", "Kloon die bevriest op grote antwoorden",
                 "Halve commandoset; na een meerdelig antwoord van 20 bytes of meer (zoals het chassisnummer) "
                 "zwijgt hij volledig tot de verbinding opnieuw wordt gemaakt.", freeze_total_bytes=20, **_HALF),
    CloneProfile("kloon_kapt_af", "Kloon die grote antwoorden afkapt",
                 "Halve commandoset; een meerdelig antwoord van 20 bytes of meer (zoals het chassisnummer) komt "
                 "afgekapt aan, na het eerste stukje.", truncate_total_bytes=20, **_HALF),
    CloneProfile("kloon_valt_weg", "Kloon die de verbinding verliest",
                 "Halve commandoset; hangt zelf op na 30 commando's.", drop_after_commands=30, **_HALF),
)}
GENUINE = PROFILES["echt"]


def get(profile: "str | CloneProfile | None") -> CloneProfile:
    """Resolve a profile key (or pass a CloneProfile through). None = genuine. Unknown key -> ValueError (Dutch)."""
    if profile is None:
        return GENUINE
    if isinstance(profile, CloneProfile):
        return profile
    key = str(profile).strip().lower().replace("-", "_")
    if key not in PROFILES:
        raise ValueError(f"onbekend kloon-profiel {profile!r}; kies uit {', '.join(PROFILES)}")
    return PROFILES[key]


def describe() -> list[dict]:
    """For docs/tests: key, label, description, which AT commands answer `?`."""
    return [{"key": p.key, "label_nl": p.label_nl, "description_nl": p.description_nl, "banner": p.banner,
             "missing": list(p.missing), "freeze_total_bytes": p.freeze_total_bytes,
             "truncate_total_bytes": p.truncate_total_bytes,
             "drop_after_commands": p.drop_after_commands, "extra_latency_s": p.extra_latency_s}
            for p in PROFILES.values()]
