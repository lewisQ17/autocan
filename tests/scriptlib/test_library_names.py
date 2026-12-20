"""The additive changes to autocan/script/names.py."""
from autocan.kb import pids as kb_pids
from autocan.script import lint, parse
from autocan.script.names import BASE_ALIASES, DOTTED_PREFIXES, canonical, resolve_pid, signal_names
from autocan.session.aliases import ALIASES_NL

NEW = {"katalysatortemperatuur": 0x3C, "looptijd_motor": 0x1F, "km_met_motorlampje": 0x21, "km_sinds_wissen": 0x31}


def test_new_aliases_point_at_real_pids():
    keys = {p.key for p in kb_pids.all()}
    for name, pid in NEW.items():
        assert BASE_ALIASES[name] in keys
        assert resolve_pid(name) == pid, name
        assert name in signal_names()
    assert canonical("looptijd_motor") == "run_time"


def test_every_alias_still_targets_a_known_key_or_a_dotted_namespace():
    from autocan.script.names import subkey_pids
    keys = {p.key for p in kb_pids.all()} | set(subkey_pids())          # a sub-value (mil, def_level ...) is published by a PID under its own key
    for name, key in BASE_ALIASES.items():
        assert key in keys, name


def test_manufacturer_values_are_a_known_namespace_for_the_linter():
    assert "mfr." in DOTTED_PREFIXES and "dbc." in DOTTED_PREFIXES
    script = parse('script "m"\nzolang mfr.dpf_roet > 60 elke 5m\n  melding "Roetfilter {mfr.dpf_roet} %"\n')
    assert [d for d in lint(script) if "begint niet met" in d.msg] == []
    other = parse('script "m"\nzolang abc.x > 60 elke 5m\n  melding "x"\n')
    assert [d for d in lint(other) if "begint niet met" in d.msg]


def _numbers_published_by_the_decoders():
    """Bus keys that a PID answer really fills with a number (every sensor present / only some present)."""
    real = set()
    for p in kb_pids.all():
        if p.key.startswith("supported_"):
            continue
        for fill in (0x40, 0x80, 0xFF):
            try:
                values = kb_pids.decode(p.pid, bytes([fill]) * max(p.bytes, 1))
            except Exception:  # noqa: BLE001 - a decoder that dislikes dummy bytes contributes nothing
                continue
            real.update(v.key for v in values if v.value is not None)
    return real


def test_every_plain_name_points_at_a_key_a_pid_answer_really_publishes():
    # live audit: `roetfilter_temperatuur` pointed at `dpf_temp`, but a diesel that answers PID 7C publishes `dpf_temp_1`..., so a
    # script that read it never got a number
    real = _numbers_published_by_the_decoders()
    dead = {n: k for n, k in {**BASE_ALIASES, **ALIASES_NL}.items()
            if not k.startswith(DOTTED_PREFIXES) and k not in real}
    assert not dead, dead


def test_the_multi_sensor_names_point_at_the_first_sensor():
    assert canonical("roetfilter_temperatuur") == "dpf_temp_1"
    assert canonical("uitlaattemperatuur") == "egt_b1_1"
    assert canonical("intercooler_temperatuur") == "cact_1"
    assert canonical("gewenste_turbodruk") == "boost_cmd_a"


def test_sensor_keys_of_multi_sensor_pids_are_asked_for_from_their_pid():
    # the sensor keys appear only when the "sensor present" bits are set, so a name that points at one needs its PID polled
    assert resolve_pid("roetfilter_temperatuur") == 0x7C
    assert resolve_pid("uitlaattemperatuur") == 0x78
    assert resolve_pid("intercooler_temperatuur") == 0x77
    assert resolve_pid("gewenste_turbodruk") == 0x70
