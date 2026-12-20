import pytest

from autocan.extras import alerts as al
from autocan.session.errors import BadRequest
from autocan.session.signals import SignalBus


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def make(tmp_path, rules=None):
    bus, clk, ev = SignalBus(), Clock(), []
    ua = al.UserAlerts(tmp_path, bus, lambda k, v: ev.append((k, v)), clk)
    if rules is not None:
        ua.put({"rules": rules})
    return bus, clk, ev, ua


def pub(bus, clk, key, v, unit=""):
    bus.publish(key, v, unit, "obd", key, t=clk.t)


def rule(**kw):
    return {"signal": "coolant_temp", "op": ">", "threshold": 105, "sustain_s": 2, "cooldown_s": 30, **kw}


def test_fires_after_sustain_then_clears(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [rule(message="Stop even langs de kant.", severity="ernstig")])
    pub(bus, clk, "coolant_temp", 110, "°C")
    assert ua.tick(clk.t) == []                                    # not yet sustained
    clk.t += 2.5
    pub(bus, clk, "coolant_temp", 111, "°C")
    fired = ua.tick(clk.t)
    assert len(fired) == 1 and fired[0]["source"] == "gebruiker" and fired[0]["sound"] is True
    assert fired[0]["title_nl"] == "coolant_temp boven 105 °C" and fired[0]["advice_nl"] == "Stop even langs de kant."
    clk.t += 5
    pub(bus, clk, "coolant_temp", 90, "°C")
    ua.tick(clk.t)
    clk.t += 4
    pub(bus, clk, "coolant_temp", 90, "°C")
    ua.tick(clk.t)
    assert [e[1]["state"] for e in ev] == ["actief", "voorbij"] and ua.active() == []


def test_unknown_and_stale_never_trigger_nor_clear(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [rule()])
    assert ua.tick(clk.t) == []                                    # signal never seen
    pub(bus, clk, "coolant_temp", 120)
    ua.tick(clk.t)
    clk.t += 3
    pub(bus, clk, "coolant_temp", 120)
    ua.tick(clk.t)
    assert len(ua.active()) == 1
    clk.t += 20                                                   # the value went stale: alert stays (not cleared by a guess) ...
    ua.tick(clk.t)
    assert len(ua.active()) == 1
    clk.t += 61                                                    # ... but is closed after a minute of silence
    ua.tick(clk.t)
    assert ua.active() == [] and ev[-1][1]["state"] == "voorbij"


def test_second_condition_and_cooldown(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [{"signal": "ecu_voltage", "op": "<", "threshold": 12.6, "sustain_s": 0, "cooldown_s": 600,
                                        "only_if": {"signal": "rpm", "op": ">", "threshold": 600}}])
    pub(bus, clk, "ecu_voltage", 12.0)
    pub(bus, clk, "rpm", 0)
    assert ua.tick(clk.t) == []                                    # engine off: gated
    pub(bus, clk, "rpm", 900)
    assert len(ua.tick(clk.t)) == 1
    clk.t += 10
    pub(bus, clk, "ecu_voltage", 13.8); pub(bus, clk, "rpm", 900)
    ua.tick(clk.t); clk.t += 4; pub(bus, clk, "ecu_voltage", 13.8); pub(bus, clk, "rpm", 900); ua.tick(clk.t)
    pub(bus, clk, "ecu_voltage", 12.0)
    assert ua.tick(clk.t) == []                                    # cooldown of 600 s


def test_global_off_and_rule_off(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [rule(sustain_s=0, enabled=False)])
    pub(bus, clk, "coolant_temp", 150)
    assert ua.tick(clk.t) == []
    ua.put({"rules": [rule(sustain_s=0)], "enabled": False})
    assert ua.tick(clk.t) == []


def test_validation(tmp_path):
    bus, clk, ev, ua = make(tmp_path)
    for bad in ({"rules": [{"signal": "Koelvloeistof!", "op": ">", "threshold": 1}]},
                {"rules": [{"signal": "rpm", "op": "=", "threshold": 1}]},
                {"rules": [{"signal": "rpm", "op": ">", "threshold": "veel"}]},
                {"rules": [rule(severity="paniek")]}, {"rules": "nee"}, {"enabled": "ja"},
                {"rules": [rule()] * 31}):
        with pytest.raises(BadRequest):
            ua.put(bad)


def test_persists_and_lists_presets_and_signals(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [rule()])
    pub(bus, clk, "rpm", 800, "tpm")
    g = ua.get()
    assert g["presets"] and any(s["key"] == "rpm" for s in g["signals"]) and g["rules"][0]["state"] == "geen waarde"
    assert al.UserAlerts(tmp_path, bus, lambda k, v: None, clk).get()["rules"][0]["signal"] == "coolant_temp"


def test_deleting_a_rule_closes_its_alert(tmp_path):
    bus, clk, ev, ua = make(tmp_path, [rule(sustain_s=0)])
    pub(bus, clk, "coolant_temp", 150)
    ua.tick(clk.t)
    assert ua.active()
    ua.put({"rules": []})
    assert ua.active() == []
