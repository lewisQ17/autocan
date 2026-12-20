"""The tool list is pinned: adding a tool (above all one that could write) must be a conscious change in this file."""
import re
from pathlib import Path

import pytest

from autocan.agent import tooldefs as td
from autocan.agent.tools import ToolRegistry
from autocan.agent.tooldefs import BY_NAME, TOOLS, validate

LEVEL1_SESSION = {
    "get_state", "get_vehicle", "get_dtcs", "get_freeze_frames", "get_signals", "list_pids", "read_live_pids", "list_trips",
    "get_trip", "get_perf", "get_monitor_summary", "list_learned", "get_coding_catalog", "list_coding_backups", "get_job",
    "kb_search", "kb_dtc", "list_recordings", "read_uds", "read_ecu_dtcs", "get_ecu_dids", "get_sgw", "get_keuring",
    "get_history", "list_scripts", "get_script", "validate_script", "get_script_names", "get_script_examples",
    "get_script_log", "dry_run_script", "get_estop", "list_dbc", "get_app_log", "get_agent_activity", "list_proposals",
    "press_estop"}
LEVEL1_MODULES = {
    "get_vehicle_profile", "get_manufacturer_values", "list_custom_pids", "list_car_packs", "decode_status", "decode_summary",
    "decode_messages", "decode_changed", "decode_export_dbc", "decode_export_json", "list_functions", "list_script_library",
    "list_script_packs",
    "get_doctor", "get_function", "get_proxi_view", "list_garage", "list_maintenance", "get_export_catalog", "get_dyno", "list_laps", "get_alerts", "get_mode06",
    "get_dtc_advice", "list_learned_recipes", "diff_proxi_dumps",
    "tune_status", "tune_families", "tune_ident", "tune_list_images", "tune_list_defs", "tune_tables", "tune_table",
    "tune_diff", "tune_check", "tune_list_logs", "tune_log_health",
    "tune_live_read", "tune_live_now", "tune_log_query", "tune_log_compare", "tune_proposals", "tune_session_list",
    "tune_session_get", "tune_session_markdown", "tune_requests_list", "tune_request_status"}
LEVEL2 = {
    "start_scan", "start_ecu_scan", "cancel_job", "start_recording", "stop_recording", "mark_recording", "start_monitor",
    "stop_monitor", "start_live", "stop_live", "start_drive_watch", "stop_drive_watch", "start_trip", "stop_trip", "arm_perf",
    "disarm_perf", "start_battery_test", "start_did_scan", "start_correlate", "learn_start", "learn_mark", "learn_finish",
    "learn_save", "coding_read", "save_script", "update_script", "disable_script", "load_dbc", "start_vehicle_probe",
    "add_custom_pid", "decode_start", "decode_stop", "decode_label", "decode_action", "import_proxi",
    "install_library_script", "install_script_pack", "check_script", "run_doctor", "add_garage_car", "add_maintenance", "run_dyno", "add_lap", "add_bookmark",
    "tune_log_start", "tune_log_stop", "tune_propose",
    "store_learned_recipe",
    "tune_log_config", "tune_log_import", "tune_log_note", "tune_propose_edits", "tune_session_create", "tune_session_step",
    "tune_request_action", "tune_preflight", "tune_flash_dry_run"}
LEVEL3 = {"enable_script", "send_learned_action", "clear_dtcs", "delete_trip", "delete_recording", "delete_script",
          "delete_learned", "delete_car_pack", "set_alerts"}
LEVEL4 = {"plan_coding", "plan_function", "apply_coding", "restore_coding_backup"}

PRO_LEVEL1 = {   # v5 pro areas (docs/V5.md): GET reads only
    "tune_firsttest_status", "tune_firsttest_report", "tune_mapfind_candidates", "tune_mapfind_preview", "tune_editor_packs",
    "tune_editor_compare", "tune_formats", "tune_checksums", "tune_sensors_status", "tune_dyno_correction", "tune_dyno_runs",
    "tune_dyno_sheets", "tune_signals_status", "tune_signals_proposals", "tune_signals_traces", "tune_signals_probe_result",
    "tune_workshop_history",
    # closer 2026-12-16: read paths that had no tool, plus the editor's in-memory session reads
    "tune_firsttest_run", "tune_signals_record_status", "tune_signals_confirmed", "tune_signals_requests", "tune_dyno_run",
    "tune_dyno_sheet", "tune_editor_session", "tune_editor_editset",
    "tune_extern_status", "tune_extern_job", "tune_eigen_lezen_status", "tune_eigen_lezen_job"}
PRO_LEVEL2 = {   # analysis, drafts and read-only bus requests; saving/fixing only via tune_request_action (v4.2)
    "tune_firsttest_new_run", "tune_firsttest_step", "tune_firsttest_cancel", "tune_mapfind_scan", "tune_mapfind_compare",
    "tune_mapfind_draft", "tune_checksum_report", "tune_checksum_calc", "tune_regions_preview", "tune_dyno_analyze",
    "tune_dyno_roadload", "tune_dyno_average", "tune_dyno_overlay", "tune_signals_probe", "tune_signals_record_start",
    "tune_signals_record_stop", "tune_signals_analyse", "tune_signals_request_confirm",
    # the pro editor for agents: in memory only; applying stays a request the human approves
    "tune_editor_start", "tune_editor_op", "tune_editor_axis", "tune_editor_undo", "tune_editor_redo", "tune_editor_check",
    "tune_editor_propose", "tune_extern_request", "tune_extern_snapshot"}

V6_LEVEL1 = {   # v6 workbench (docs/V6.md): reads only
    "v6_status", "v6_topology", "v6_module", "v6_module_dtcs", "v6_dtc_detail", "v6_recipes", "v6_recipe", "v6_runs", "v6_run",
    "v6_udslog", "v6_reports", "v6_report"}
V6_LEVEL2 = {   # scan, preflight and run *requests*: a run only starts after the human approves it; stop is always allowed
    "v6_scan", "v6_preflight", "v6_request_run", "v6_run_stop"}


def names(level):
    return {t.name for t in TOOLS if t.level == level}


def test_complete_list_per_level_is_pinned():
    assert names(1) == LEVEL1_SESSION | LEVEL1_MODULES | PRO_LEVEL1 | V6_LEVEL1
    assert names(2) == LEVEL2 | PRO_LEVEL2 | V6_LEVEL2
    assert names(3) == LEVEL3
    assert names(4) == LEVEL4
    assert len(TOOLS) == len(BY_NAME)


@pytest.mark.parametrize("bad", ["approve", "reject", "level", "token", "settings", "setting", "connect", "send_can", "send_frame",
                                 "uds_write", "write", "release_estop", "estop_release", "test_action", "test_learned",
                                 "integration", "gps", "upload", "export_zip", "discover"])
def test_no_tool_can_change_rights_or_send_freely(bad):
    assert not any(bad in t.name for t in TOOLS), [t.name for t in TOOLS if bad in t.name]


def test_every_tool_has_a_handler_or_a_route():
    for t in TOOLS:
        assert hasattr(ToolRegistry, f"_t_{t.name}") or t.route is not None, t.name


def test_a_route_tool_never_targets_a_human_only_route():
    ui_only = re.compile(r"^/api/(agent/(level|tokens|proposals)|coding/(apply|backups/[^/]+/restore)|learned/[^/]+/test|"
                         r"scripts/estop/release|settings|integrations|gps)")
    for t in TOOLS:
        if t.route:
            assert not ui_only.match(t.route.path), (t.name, t.route.path)
            assert t.route.path.startswith("/api/") and ".." not in t.route.path
            assert t.route.method in ("GET", "POST", "PUT", "DELETE")


def test_tune_tools_stay_at_read_propose_and_request_levels():
    """docs/V4.md T6 + v4.2: Tunen tools only at level 1 (read) and 2 (log, propose, request, read-only write checks). Never a
    tool that applies, exports, flashes, marks stock or sets limits/roles itself: an agent may only REQUEST those."""
    from autocan.agent import policy
    from autocan.tune import requests as treq
    tune = {t.name: t for t in TOOLS if t.name.startswith("tune_")}
    assert {n for n, t in tune.items() if t.level == 1} == {
        "tune_status", "tune_families", "tune_ident", "tune_list_images", "tune_list_defs", "tune_tables", "tune_table",
        "tune_diff", "tune_check", "tune_list_logs", "tune_log_health",
        "tune_live_read", "tune_live_now", "tune_log_query", "tune_log_compare", "tune_proposals", "tune_session_list",
        "tune_session_get", "tune_session_markdown", "tune_requests_list", "tune_request_status"} | PRO_LEVEL1
    assert {n for n, t in tune.items() if t.level == 2} == {
        "tune_log_start", "tune_log_stop", "tune_propose", "tune_log_config", "tune_log_import", "tune_log_note",
        "tune_propose_edits", "tune_session_create", "tune_session_step", "tune_request_action", "tune_preflight",
        "tune_flash_dry_run"} | PRO_LEVEL2
    assert all(t.level <= 2 for t in tune.values())
    assert not set(BY_NAME) & policy.TUNE_NEVER
    for t in TOOLS:
        if t.route:
            assert not policy.TUNE_HUMAN_ONLY_PATH.match(t.route.path), (t.name, t.route.path)
    for bad in ("apply", "export", "stock", "limit", "delete", "plugin", "role", "approve", "reject"):
        assert not any(bad in n for n in tune), bad
    assert [n for n in tune if "flash" in n] == ["tune_flash_dry_run"], "the only flash tool is the bus-free dry-run"
    assert BY_NAME["tune_flash_dry_run"].route.path == "/api/tune/checks/dry_run" and not BY_NAME["tune_flash_dry_run"].touches_bus
    assert BY_NAME["tune_preflight"].route.path == "/api/tune/checks/preflight"
    # requests: exactly the human-only actions the owner allowed an agent to ask for; plug-ins are never requestable
    kinds = BY_NAME["tune_request_action"].schema["properties"]["kind"]["enum"]
    assert tuple(kinds) == policy.TUNE_REQUEST_KINDS == treq.KINDS
    assert not set(kinds) & policy.TUNE_NOT_REQUESTABLE and set(treq.NOT_REQUESTABLE) == policy.TUNE_NOT_REQUESTABLE
    assert BY_NAME["tune_request_action"].route.path == "/api/tune/requests"
    assert BY_NAME["tune_request_status"].schema["properties"]["id"]["pattern"] == r"^tr_[0-9a-f]{12}$"
    for path in ("/api/tune/apply", "/api/tune/export/abc", "/api/tune/flash/start", "/api/tune/flash/preflight",
                 "/api/tune/limits", "/api/tune/images/abc/stock", "/api/tune/images/abc", "/api/tune/plugins",
                 "/api/tune/defs/abc/roles", "/api/tune/requests/tr_000000000000/approve",
                 "/api/tune/requests/tr_000000000000/reject"):
        assert policy.TUNE_HUMAN_ONLY_PATH.match(path), path
    for path in ("/api/tune/status", "/api/tune/propose", "/api/tune/logs/start", "/api/tune/tables", "/api/tune/requests",
                 "/api/tune/requests/tr_000000000000", "/api/tune/checks/preflight", "/api/tune/checks/dry_run"):
        assert not policy.TUNE_HUMAN_ONLY_PATH.match(path), path
    schemas = str([t.schema for t in tune.values()])
    for word in ("charger_connected", "serial", "confirm"):
        assert word not in schemas, word


def test_pro_tools_never_reach_a_human_only_pro_route_and_request_kinds_cover_pro_changes():
    """v5: every changing pro action is either human-only (server fence) or a v4.2 request kind; no agent tool hits one."""
    from autocan.server.app import _UI_ONLY_PRO_WRITE, _UI_ONLY_WORKSHOP
    for t in TOOLS:
        if t.route is None:
            continue
        if t.route.method != "GET":
            assert not _UI_ONLY_PRO_WRITE.match(t.route.path), t.name
        assert not _UI_ONLY_WORKSHOP.match(t.route.path.replace("{id}", "wv_000000000000")), t.name
    for path in ("/api/tune/checksums/fix", "/api/tune/formats/import", "/api/tune/formats/merge", "/api/tune/formats/defs",
                 "/api/tune/pro/mapfind/save", "/api/tune/pro/discover/proposals/pr_000000000000/confirm",
                 "/api/tune/pro/discover/requests/rq_000000000000/approve", "/api/tune/pro/firsttest/runs/ft_000000000000/save",
                 "/api/tune/pro/sensors", "/api/tune/pro/sensors/start", "/api/tune/pro/dyno/sheets",
                 "/api/tune/pro/dyno/runs/abc", "/api/tune/pro/dyno/sheets/abc",
                 "/api/tune/pro/extwrite/jobs", "/api/tune/pro/extwrite/jobs/ew_000000000000/checklist",
                 "/api/tune/pro/extwrite/jobs/ew_000000000000/finish",
                 "/api/tune/pro/ownread/configs", "/api/tune/pro/ownread/configs/or_000000000000",
                 "/api/tune/pro/ownread/configs/or_000000000000/probe", "/api/tune/pro/ownread/configs/or_000000000000/read",
                 "/api/tune/pro/ownread/job/cancel"):
        assert _UI_ONLY_PRO_WRITE.match(path), path
    for path in ("/api/tune/pro/mapfind/scan", "/api/tune/pro/mapfind/export", "/api/tune/checksums/report",
                 "/api/tune/pro/dyno/analyze", "/api/tune/pro/discover/proposals/pr_000000000000/request",
                 "/api/tune/pro/firsttest/runs", "/api/tune/formats/split",
                 "/api/tune/pro/extwrite/jobs/ew_000000000000/snapshot/after", "/api/tune/pro/extwrite/request",
                 "/api/tune/pro/ownread/status", "/api/tune/pro/ownread/job"):
        assert not _UI_ONLY_PRO_WRITE.match(path), path
    assert _UI_ONLY_WORKSHOP.match("/api/tune/workshop/customers") and _UI_ONLY_WORKSHOP.match("/api/tune/workshop")
    assert not _UI_ONLY_WORKSHOP.match("/api/tune/workshop/vehicles/wv_000000000000/history")
    assert {"mapfind_save", "checksum_fix"} <= set(BY_NAME["tune_request_action"].schema["properties"]["kind"]["enum"])
    for name in PRO_LEVEL1 | PRO_LEVEL2:
        assert BY_NAME[name].route is not None and BY_NAME[name].route.path.startswith("/api/tune/"), name
    for name in ("tune_firsttest_step", "tune_signals_probe", "tune_signals_record_start"):
        assert BY_NAME[name].touches_bus, name
    assert "autobaud" not in BY_NAME["tune_firsttest_step"].schema["properties"]
    assert "save" not in BY_NAME["tune_dyno_analyze"].schema["properties"]
    assert "store" not in BY_NAME["tune_regions_preview"].schema["properties"]
    assert "role" not in str(BY_NAME["tune_mapfind_draft"].schema)


def test_server_fences_request_approval_for_the_ui_only():
    from autocan.server.app import _UI_ONLY
    assert _UI_ONLY.match("/api/tune/requests/tr_000000000000/approve")
    assert _UI_ONLY.match("/api/tune/requests/tr_000000000000/reject")
    assert not _UI_ONLY.match("/api/tune/requests")


def test_route_arguments_exist_in_the_schema():
    for t in TOOLS:
        if t.route is None:
            continue
        props = t.schema.get("properties", {})
        for a in (*t.route.path_args, *t.route.query_args):
            assert a in props, (t.name, a)
        for a in t.route.path_args:
            assert "{" + a + "}" in t.route.path
            # a path value can never contain a slash or dots-only: it must match a strict pattern
            assert "pattern" in props[a], (t.name, a)


def test_reads_are_get_and_writes_are_not_level_1():
    for t in TOOLS:
        if t.route and t.level == 1:
            assert t.route.method == "GET", t.name
        if t.route and t.route.method != "GET":
            assert t.level >= 2, t.name


def test_levels_are_valid_and_descriptions_present_and_short():
    for t in TOOLS:
        assert t.level in (1, 2, 3, 4)
        assert 10 < len(t.description) < 400, t.name
        assert t.schema["type"] == "object"


def test_destructive_and_sending_tools_need_confirm_or_level_3():
    for n in ("clear_dtcs", "delete_trip", "delete_recording", "delete_script", "delete_learned", "delete_car_pack",
              "apply_coding", "restore_coding_backup"):
        assert "confirm" in BY_NAME[n].schema["required"], n
        assert validate(BY_NAME[n].schema, {"confirm": False, **{k: "abc1" for k in BY_NAME[n].schema["required"] if k != "confirm"}})


def test_coding_tools_do_not_accept_a_charger_claim():
    for n in LEVEL4:
        assert "charger_connected" not in BY_NAME[n].schema.get("properties", {})


def test_not_available_list_covers_the_documented_exclusions():
    text = " ".join(w for w, _ in td.NOT_AVAILABLE).lower()
    for word in ("instellingen", "noodstop", "adapter", "can-berichten", "integraties", "veiligheidsrelevante"):
        assert word in text


def test_no_ai_wording_in_the_package():
    root = Path(td.__file__).parent
    bad = []
    for f in root.glob("*.py"):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if re.search(r"\bAI\b|\bai_[a-z]|\bAiService\b|chatbot|LLM", line):
                bad.append(f"{f.name}:{i}: {line.strip()[:80]}")
    assert not bad, bad


@pytest.mark.parametrize("schema,value,ok", [
    ({"type": "integer", "minimum": 0, "maximum": 5}, 3, True),
    ({"type": "integer", "minimum": 0, "maximum": 5}, True, False),
    ({"type": "integer", "minimum": 0, "maximum": 5}, 6, False),
    ({"type": "integer"}, 1.5, False),
    ({"type": "number"}, float("nan"), False),
    ({"type": "string", "maxLength": 3}, "abcd", False),
    ({"type": "boolean", "enum": [True]}, False, False),
    ({"type": "boolean", "enum": [True]}, True, True),
    ({"type": "integer", "enum": [0, 1]}, True, False),
    ({"type": "object", "properties": {}, "additionalProperties": False}, {"x": 1}, False),
    ({"type": "object", "additionalProperties": True}, {"x": 1}, True),
    ({"type": "array", "maxItems": 1, "items": {"type": "string"}}, ["a", "b"], False),
])
def test_validate(schema, value, ok):
    assert (validate(schema, value) is None) is ok


def test_firsttest_step_seconds_match_the_route():
    """Audit 2026-12-16: the route takes idle_log 30-600 s and drive_log 60-1800 s; the schema must allow that range."""
    sec = td.BY_NAME["tune_firsttest_step"].schema["properties"]["seconds"]
    assert sec["minimum"] == 30 and sec["maximum"] == 1800
