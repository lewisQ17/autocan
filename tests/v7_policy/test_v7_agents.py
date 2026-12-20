"""v7: everything the owner may now do on a drive-critical module, an agent/MCP/script never does; it can only propose."""
import re

from autocan.agent import policy
from autocan.agent.tooldefs import BY_NAME, TOOLS


def test_no_tool_for_the_v7_human_doors():
    assert not set(BY_NAME) & policy.V7_NEVER
    for t in TOOLS:
        assert not any(w in t.name for w in ("critical", "rijkritisch")), t.name
        if t.route:
            probe = re.sub(r"\{[^}]+\}", "x1", t.route.path)
            if t.route.method != "GET":
                assert not policy.V7_HUMAN_ONLY_PATH.match(probe), (t.name, probe)
    for path in ("/api/coding/critical/plan", "/api/coding/critical/apply", "/api/coding/critical/restore"):
        assert policy.V7_HUMAN_ONLY_PATH.match(path)


def test_agent_coding_policy_still_refuses_unknown_bytes():
    import pytest
    from autocan.core.model import Blocked
    with pytest.raises(Blocked):
        policy.check_coding_changes([{"byte": 3, "value": 1}], catalog={})


def test_policy_text_says_proposal_only():
    assert "voorstel" in policy.V7_NEVER_TEXT and "mens" in policy.V7_NEVER_TEXT
