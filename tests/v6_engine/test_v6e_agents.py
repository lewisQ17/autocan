"""Agents and v6 (docs/V6.md §3.1, V4 T6/T7): read at level 1; scan, preflight (never a token), ask for a run and stop at
level 2. No tool can start a run, answer a step, clear fault codes, confirm learned recipes, apply a replacement or change
displays."""
import re

from autocan.agent import policy
from autocan.agent.tooldefs import BY_NAME, TOOLS
from autocan.server.app import _UI_ONLY_V6

V6_L1 = {"v6_status", "v6_topology", "v6_module", "v6_module_dtcs", "v6_dtc_detail", "v6_recipes", "v6_recipe", "v6_runs",
         "v6_run", "v6_udslog", "v6_reports", "v6_report"}
V6_L2 = {"v6_scan", "v6_preflight", "v6_request_run", "v6_run_stop"}


def test_v6_tools_per_level_pinned():
    v6 = {t.name: t for t in TOOLS if t.name.startswith("v6_")}
    assert {n for n, t in v6.items() if t.level == 1} == V6_L1
    assert {n for n, t in v6.items() if t.level == 2} == V6_L2
    assert set(v6) == V6_L1 | V6_L2


def test_no_v6_tool_reaches_a_human_path_or_changes_anything():
    for t in TOOLS:
        if t.route and t.route.path.startswith("/api/v6/"):
            probe = re.sub(r"\{[^}]+\}", "x1", t.route.path)
            if t.route.method != "GET":
                assert not _UI_ONLY_V6.match(probe), (t.name, probe)
                assert not policy.V6_HUMAN_ONLY_PATH.match(probe), (t.name, probe)
            assert t.route.method in ("GET", "POST")
    assert not set(BY_NAME) & policy.V6_NEVER
    for bad in ("start_run", "answer", "clear", "confirm", "apply", "undo", "display", "approve", "reject", "learn"):
        assert not any(bad in n for n in BY_NAME if n.startswith("v6_")), bad
    assert BY_NAME["v6_preflight"].route.path == "/api/v6/runs/preflight"
    assert BY_NAME["v6_request_run"].route.path == "/api/v6/requests"
    assert "run_token" not in str(BY_NAME["v6_preflight"].schema) and "confirm" not in str(BY_NAME["v6_request_run"].schema)
    for path in ("/api/v6/runs", "/api/v6/runs/x/answer", "/api/v6/modules/x/dtcs/clear", "/api/v6/learn/drafts/x/confirm",
                 "/api/v6/replace/plans/x/apply", "/api/v6/displays/x", "/api/v6/requests/x/approve"):
        assert policy.V6_HUMAN_ONLY_PATH.match(path), path


async def test_agent_preflight_gets_no_token_through_the_app(client):
    from tests.server.srv_helpers import connect_sim, sess
    await connect_sim(client)
    s = sess(client)
    s.v6.engine._catalog_source = lambda: []
    r = await client.post("/api/v6/runs/preflight", json={"recipe_id": "x_y", "ecu_key": "7E0"},
                          headers={"Authorization": "Bearer t"})
    assert r.status in (404, 200)
    if r.status == 200:
        assert (await r.json())["run_token"] is None
