import pytest

from autocan.agent import policy
from autocan.core.model import Blocked


def test_nothing_in_the_giulia_catalog_is_released_for_agents():
    from autocan.kb import coding_giulia as cat
    assert policy.AGENT_CODING_ALLOWED_KEYS == frozenset()
    for fn in cat.CATALOG:
        with pytest.raises(Blocked):
            policy.check_coding_changes([{"byte": fn.byte, "or": 1}])


def test_adas_byte_names_the_function_and_refuses():
    with pytest.raises(Blocked) as e:
        policy.check_coding_changes([{"byte": 166, "or": 0x8C}])
    assert "Filepiloot" in str(e.value) and "mens" in str(e.value)


def test_unknown_byte_is_refused_not_guessed():
    with pytest.raises(Blocked) as e:
        policy.check_coding_changes([{"byte": 12, "value": 1}])
    assert "weet niet" in str(e.value)


def test_forbidden_byte_66_has_its_own_reason():
    with pytest.raises(Blocked) as e:
        policy.check_coding_changes([{"byte": 66, "value": 1}])
    assert "66" in str(e.value)


def test_a_released_function_passes_but_a_second_unreleased_change_still_blocks():
    from autocan.kb import coding_giulia as cat
    ok = frozenset({"menu_bordafwijking"})
    policy.check_coding_changes([{"byte": 202, "or": 1}], allowed=ok)
    with pytest.raises(Blocked):
        policy.check_coding_changes([{"byte": 202, "or": 1}, {"byte": 166, "or": 1}], allowed=ok)
    assert cat.BY_BYTE[202].key == "menu_bordafwijking"


def test_malformed_change_shapes():
    with pytest.raises(Blocked):
        policy.check_coding_changes([{"byte": 1}], allowed=frozenset({"x"}), catalog={1: type("F", (), {"key": "x", "name_nl": "x"})()})
    with pytest.raises(Blocked):
        policy.check_coding_changes([{"byte": 1, "value": 1, "or": 1}])


@pytest.mark.parametrize("item,ok", [
    ({"id": "spiegels", "name_nl": "Spiegels inklappen", "category": "comfort", "safety_relevant": False}, True),
    ({"id": "x", "name_nl": "Stuurverwarming", "category": "comfort", "safety_relevant": False}, True),
    ({"id": "x", "name_nl": "Gordelalarm uit", "category": "comfort", "safety_relevant": False}, False),
    ({"id": "esc_uit", "name_nl": "ESC uitzetten", "category": "x", "safety_relevant": False}, False),
    ({"id": "x", "name_nl": "Dodehoekassistent", "category": "x", "safety_relevant": False}, False),
    ({"id": "x", "name_nl": "Dagrijlicht aanpassen", "category": "x", "safety_relevant": False}, False),
    ({"id": "x", "name_nl": "Iets", "category": "comfort", "safety_relevant": True}, False),
    ({"id": "x", "name_nl": "Iets", "category": "comfort"}, False),
    ({"id": "x", "name_nl": "Iets", "category": "comfort", "safety_relevant": None}, False),
    ({"id": "x", "name_nl": "Iets", "category": "comfort", "safety_relevant": "nee"}, False),
    (None, False), ("tekst", False),
])
def test_check_function_fails_closed(item, ok):
    if ok:
        policy.check_function(item)
    else:
        with pytest.raises(Blocked):
            policy.check_function(item)
