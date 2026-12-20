import pytest

from autocan.service import forbidden as fb
from tests.v6_engine.v6e_fakes import recipe


def test_constants_match_contract():
    assert fb.ALLOWED_RECIPE_SIDS == frozenset({0x10, 0x3E, 0x22, 0x19, 0x14, 0x2F, 0x31, 0x2E, 0x27, 0x11})
    assert {0x34, 0x36, 0x3D, 0x23, 0x28, 0x85} <= fb.NEVER_SIDS
    assert fb.NEVER_ROLES == frozenset({"immo", "keyless", "wcm", "peps", "sgw"})
    assert fb.LEARNED_NEVER_ROLES == fb.NEVER_ROLES | {"rfhub"}
    assert fb.FORBIDDEN_WRITE_DIDS == frozenset({0xF190, 0xF18C})


@pytest.mark.parametrize("text", [
    "Sleutel programmeren", "Key programming", "key prog", "Immobilizer uitlezen", "Startonderbreker", "PIN code lezen",
    "Kilometerstand aanpassen", "km-stand", "odometer correction", "VIN schrijven", "EGR off", "EGR uit", "DPF off",
    "DPF delete", "DPF verwijderen", "roetfilter verwijderen", "kat uit", "catalyst off", "lambda off", "Readiness zetten",
    "AutoAuth", "SGW unlock", "Wegfahrsperre", "Chiave programmare", "Schlüssel anlernen",
])
def test_forbidden_words(text):
    assert fb.text_forbidden(text)


@pytest.mark.parametrize("text", ["DPF-regeneratie forceren", "Geforceerde roetfilterregeneratie", "ABS ontluchten",
                                  "Olie-interval resetten", "Jouw eigen sleutelbestand is nodig", "TPMS-sensoren aanleren"])
def test_allowed_words(text):
    assert fb.text_forbidden(text) is None


def test_ok_recipe_has_no_problems():
    assert fb.recipe_problems(recipe(), learned=False) == []


@pytest.mark.parametrize("step", [
    {"id": "x", "type": "raw", "sid": 0x34}, {"id": "x", "type": "raw", "sid": 0x36}, {"id": "x", "type": "raw", "sid": 0x3D},
    {"id": "x", "type": "session", "session": 2},
    {"id": "x", "type": "write", "did": "0xF190", "_did": 0xF190, "data": "00", "backup": True},
    {"id": "x", "type": "write", "did": "0xF18C", "_did": 0xF18C, "data": "00", "backup": True},
    {"id": "x", "type": "write", "did": "0x1234", "_did": 0x1234, "data": "00", "backup": False},
    {"id": "x", "type": "io", "did": "0x1234", "_did": 0x1234, "control": "zet_aan", "state": "01"},
    {"id": "x", "type": "routine", "op": "wis", "rid": "0x0203", "_rid": 0x0203},
    {"id": "x", "type": "security", "level": 2},
])
def test_bad_steps_refused(step):
    assert fb.step_problem(step, "bcm", learned=False)


@pytest.mark.parametrize("role", ["immo", "keyless", "wcm", "peps", "sgw"])
def test_never_roles(role):
    assert fb.step_problem({"id": "s", "type": "session", "session": 3}, role, learned=False)
    r = recipe(module={"role": role, "names": [], "tx_id": None, "rx_id": None, "extended": True, "bus": 0}, critical=False)
    assert fb.recipe_problems(r, learned=False)


def test_rfhub_only_bundled_tpms():
    mod = {"role": "rfhub", "names": ["RF HUB"], "tx_id": None, "rx_id": None, "extended": True, "bus": 0}
    tpms = recipe(module=mod, critical=False, kind="service", category="banden", name_nl="TPMS-sensoren aanleren",
                  steps=[{"id": "s1", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101}])
    assert fb.recipe_problems(tpms, learned=False) == []
    assert fb.recipe_problems(tpms, learned=True)                       # learned: never on the RF hub
    assert fb.recipe_problems({**tpms, "category": "comfort"}, learned=False)


def test_learned_security_on_bcm_refused():
    step = {"id": "s", "type": "security", "level": 1}
    assert fb.step_problem(step, "bcm", learned=True)
    assert fb.step_problem(step, "ipc", learned=True)
    # v7 (docs/V7.md §3): 0x27 on a critical module is no longer refused by the list; the guard then asks the human's
    # second confirmation (rijkritisch) and the owner's pinned key file. tests/v7_policy pins that.
    assert fb.step_problem(step, "abs", learned=True) is None
    assert fb.step_problem(step, "rfhub", learned=True)


def test_learned_write_on_ecm_allowed_since_v7_ipc_refused():
    step = {"id": "s", "type": "write", "did": "0x1234", "_did": 0x1234, "data": "00", "backup": True}
    assert fb.step_problem(step, "ecm", learned=True) is None      # v7: human + rijkritisch confirmation (guard)
    assert fb.step_problem(step, "tcm", learned=True) is None
    assert fb.step_problem(step, "ipc", learned=True)              # odometer lives in the cluster: never
    assert fb.step_problem(step, "ecm", learned=False) is None


def test_reset_only_last_step_of_bundled():
    steps = [{"id": "s1", "type": "session", "session": 3}, {"id": "s2", "type": "reset", "reset": 1}]
    r = recipe(kind="service", steps=steps)
    assert fb.recipe_problems(r, learned=False) == []
    assert fb.recipe_problems(recipe(kind="service", steps=list(reversed(steps))), learned=False)
    assert fb.recipe_problems(r, learned=True)
    assert fb.recipe_problems(recipe(kind="service", steps=[{"id": "s2", "type": "reset", "reset": 2}]), learned=False)


def test_write_only_in_service_recipes():
    w = {"id": "s", "type": "write", "did": "0x1234", "_did": 0x1234, "data": "00", "backup": True}
    assert fb.recipe_problems(recipe(kind="actuator", steps=[w]), learned=False)
    assert fb.recipe_problems(recipe(kind="service", steps=[w]), learned=False) == []


def test_forbidden_word_in_recipe_text():
    assert fb.recipe_problems(recipe(name_nl="EGR uit zetten"), learned=False)
    assert fb.recipe_problems(recipe(kind="service", name_nl="DPF-regeneratie", category="uitlaat"), learned=False) == []


CRITICAL = ("ecm", "tcm", "abs", "eps", "epb", "sas", "orc", "radar", "camera")


def _learned(role, steps):
    mod = {"role": role, "names": ["X"], "tx_id": None, "rx_id": None, "extended": True, "bus": 0}
    return recipe(module=mod, kind="service", source="eigen", confidence="eigen", steps=steps)


@pytest.mark.parametrize("role", CRITICAL)
def test_learned_write_on_every_critical_role_needs_human_confirmation(role, tmp_path):
    """v7: no longer refused by the list, but the guard refuses without the second (rijkritisch) confirmation."""
    from autocan.core.model import Blocked
    from tests.v6_engine.test_v6e_guard import ctx
    from tests.v6_engine.v6e_fakes import make
    w = {"id": "s3", "type": "write", "did": "0x2001", "_did": 0x2001, "data": "00", "backup": True}
    r = _learned(role, [{"id": "s1", "type": "session", "session": 3}, w,
                        {"id": "s4", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101}])
    assert fb.recipe_problems(r, learned=True) == []
    assert fb.needs_critical_confirm(r)
    s, _, _ = make(tmp_path / "h")
    with pytest.raises(Blocked):
        s.guard.check_service_run(s.vehicle["ecus"][0], r, w, ctx())


@pytest.mark.parametrize("role", CRITICAL)
def test_learned_security_on_every_critical_role_needs_human_confirmation(role, tmp_path):
    from autocan.core.model import Blocked
    from tests.v6_engine.test_v6e_guard import ctx
    from tests.v6_engine.v6e_fakes import make
    sec = {"id": "s2", "type": "security", "level": 1}
    after = ({"id": "s3", "type": "write", "did": "0x0100", "_did": 0x0100, "data": "AB", "backup": True} if role == "ecm"
             else {"id": "s3", "type": "routine", "op": "start", "rid": "0x0101", "_rid": 0x0101})   # ECM: no 31 after 27
    r = _learned(role, [{"id": "s1", "type": "session", "session": 3}, sec, after])
    assert fb.recipe_problems(r, learned=True) == []
    assert fb.step_problem(sec, role, learned=False) is None     # bundled vetted recipes keep 0x27
    s, _, _ = make(tmp_path / "h")
    with pytest.raises(Blocked):
        s.guard.check_service_run(s.vehicle["ecus"][0], r, sec, ctx())


def test_learned_roles_v7():
    from autocan.service.roles import CRITICAL_ROLES
    assert fb.LEARNED_NO_WRITE_ROLES == frozenset({"ipc"})
    assert fb.LEARNED_NO_SECURITY_ROLES == frozenset({"bcm", "ipc", "rfhub", "sgw"})
    assert fb.LEARNED_CRITICAL_CONFIRM_ROLES == CRITICAL_ROLES
