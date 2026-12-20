"""v3 fixer: several custom PIDs on the same command all reach the profile."""
from autocan.vehicles.commands import command_from_expression
from autocan.vehicles.obdb import ObdbBundle
from autocan.vehicles.packs import PackStore
from autocan.vehicles.profile import ProfileResolver, facts_from_vehicle

GIULIA = {"vin": "ZARFAEEN5J7612345", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "ecus": []}


def test_second_and_third_custom_pid_on_the_same_command_are_kept(tmp_path):
    def mk(name, expr):
        return command_from_expression(header="7E0", command_id="221234", expr_text=expr, name=name, unit="", vmin=None,
                                       vmax=None, source="eigen")
    cmds = [mk("een", "A"), mk("twee", "B"), mk("drie", "[A:B]")]
    p = ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p"), lambda: cmds).resolve(facts_from_vehicle(GIULIA, {}))
    mine = [c for c in p.commands if c.key == cmds[0].key]
    assert len(mine) == 1
    assert [s.name for s in mine[0].signals] == ["een", "twee", "drie"]
    assert len({s.id for s in mine[0].signals}) == 3


def test_year_from_a_non_north_american_vin_is_a_guess_and_a_chosen_year_is_not(tmp_path):
    eu = {"vin": "ZARFAEEN5J7612345", "vin_info": {"manufacturer": "Alfa Romeo", "model_year": 2018}, "ecus": []}
    us = {"vin": "1C4RJFBG0JC123456", "vin_info": {"manufacturer": "Jeep", "model_year": 2018}, "ecus": []}
    f = facts_from_vehicle(eu, {})
    assert f.year == 2018 and f.year_source == "vin" and f.year_uncertain is True
    assert facts_from_vehicle(eu, {"year": 2018}).year_uncertain is False
    assert facts_from_vehicle(us, {}).year_uncertain is False
    p = ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p")).resolve(f)
    assert p.signals() and all(s.confidence != "likely" for _c, s in p.signals())
    assert any("chassisnummer" in n and "modeljaar" in n for n in p.notes) and p.to_json()["year_uncertain"] is True
    chosen = ProfileResolver(ObdbBundle(), PackStore(tmp_path / "p2")).resolve(facts_from_vehicle(eu, {"year": 2018, "model": "Giulia"}))
    assert chosen.to_json()["year_uncertain"] is False
