"""What an agent may never code, even at level 4 (docs/V3.md rule 8): safety-relevant functions.

A human can still do these in the app, with the extra confirmation the UI asks for. For an agent the rule is strict and
fails closed: "unknown" is treated as "not allowed", because AutoCAN cannot know what an arbitrary byte does.

Two entry points:
- `check_coding_changes`: raw byte changes (`plan_coding`). Every touched byte must belong to a catalog function that is
  explicitly released for agents in AGENT_CODING_ALLOWED_KEYS. The set is empty on purpose: every function in the bundled
  Giulia catalog is either a driver-assistance function (filepiloot, verkeersborden, hand-op-stuur, intelligente snelheid,
  bordafwijking), changes how the throttle answers (race-stand) or is refused outright (afstandsstart). None of them
  has been judged harmless, so none is released. Release a key here only after a person has decided that, in review.
- `check_function`: an item from GET /api/functions (FUNCTIONS module). Allowed only when `safety_relevant` is exactly
  False. Missing or null = unknown = refused. A comfort recipe with apply_mode autocan_bits passes for level 4: exact byte and
  bit from a source, one change per plan, on the block a human confirmed, and only when it is not safety-relevant.
- `check_recipe_restore`: an agent restoring a backup may touch a recipe byte only when that recipe is not safety-relevant.
"""
from __future__ import annotations

from ..i18n import t as _t
import re
from typing import Any

from ..core.model import Blocked

AGENT_CODING_ALLOWED_KEYS: frozenset[str] = frozenset()

# Words that mark a safety-relevant function in free text (names, categories). A second net behind `safety_relevant`.
_SHORT = ("adas", "aeb", "esc", "esp", "abs", "lane")                  # whole words only
_LONG = ("gordel", "seatbelt", "airbag", "rijhulp", "filepiloot", "snelwegpiloot", "dodehoek", "cruise", "noodrem",
         "stabiliteit", "remmen", "verlichting", "koplamp", "dagrijlicht", "video tijdens", "afstandsstart",
         "verkeersbord", "intelligente snelheid")                        # also as the start of a longer word
SAFETY_RE = re.compile(r"(?<![a-z])(?:" + "|".join(_SHORT) + r")(?![a-z])|(?<![a-z])(?:" + "|".join(_LONG) + ")")

_NEVER = ("Veiligheidsrelevante codering doet alleen een mens, in de app zelf, met een extra bevestiging. "
          "Een agent kan dit nooit.")


def _catalog() -> dict[int, Any]:
    from ..kb import coding_giulia as cat
    return dict(cat.BY_BYTE)


def check_coding_changes(changes: list[dict], allowed: frozenset[str] | None = None,
                         catalog: dict[int, Any] | None = None) -> None:
    """Raises Blocked (Dutch) unless every change touches a catalog function released for agents."""
    ok_keys = AGENT_CODING_ALLOWED_KEYS if allowed is None else allowed
    by_byte = _catalog() if catalog is None else catalog
    from ..kb import coding_giulia as cat
    for ch in changes:
        if "value" in ch and ("or" in ch or "and" in ch):
            raise Blocked(_t("Gebruik per byte óf value, óf or/and, niet allebei."))
        if not any(k in ch for k in ("value", "or", "and")):
            raise Blocked(_t("Elke wijziging heeft value, or of and nodig."))
        byte = ch["byte"]
        if byte in cat.FORBIDDEN_BYTES:
            raise Blocked(cat.FORBIDDEN_BYTES[byte])
        fn = by_byte.get(byte)
        if fn is None:
            raise Blocked(f"AutoCAN weet niet wat byte {byte} doet. Een agent past geen onbekende bytes aan: "
                          "doe dit zelf in de app. " + _NEVER)
        if fn.key not in ok_keys:
            raise Blocked(f"'{fn.name_nl}' (byte {byte}) is niet vrijgegeven voor agents. " + _NEVER)


def check_recipe_restore(field: dict | None) -> None:
    """A restore by an agent that changes a recipe byte: only for recipes that are explicitly not safety-relevant."""
    if not isinstance(field, dict) or field.get("safety_relevant") is not False:
        raise Blocked(f"'{str((field or {}).get('name') or 'Deze byte')[:80]}' is veiligheidsrelevant of dat is niet bekend. " + _NEVER)


def check_function(item: dict | None) -> None:
    """`item` is the entry of GET /api/functions for the requested id (None when the id is not in the list)."""
    if not isinstance(item, dict):
        raise Blocked(_t("Deze functie staat niet in de lijst van deze auto (list_functions)."))
    if item.get("safety_relevant") is not False:
        raise Blocked(f"'{str(item.get('name_nl') or item.get('id'))[:80]}' is veiligheidsrelevant of dat is niet bekend. "
                      + _NEVER)
    recipe = item.get("recipe") if isinstance(item.get("recipe"), dict) else {}
    if recipe.get("apply_mode") == "autocan_catalog" and recipe.get("catalog_key") not in AGENT_CODING_ALLOWED_KEYS:
        # AutoCAN would write a proxi byte: the catalog (not the recipe's own flag) decides, and none is released.
        raise Blocked(f"'{str(item.get('name_nl') or item.get('id'))[:80]}' schrijft een byte die niet voor agents is vrijgegeven. "
                      + _NEVER)
    text = " ".join(str(item.get(k) or "") for k in ("id", "name_nl", "category")).lower()
    hit = SAFETY_RE.search(text)
    if hit is not None:
        raise Blocked(f"'{str(item.get('name_nl') or item.get('id'))[:80]}' lijkt veiligheidsrelevant (woord: {hit.group(0)}). "
                      + _NEVER)


# ---- Tunen (docs/V4.md T4, T6, v4.2) -----------------------------------------------------------------------------------
# What an agent can never do DIRECTLY in Tunen, at any level: no tool with these names may exist, and no tool route may target a
# human-only tune path. tests/agent/test_tooldefs.py pins both. Since v4.2 an agent may REQUEST the actions in
# TUNE_REQUEST_KINDS (tool tune_request_action): the request is stored with its exact parameters and only the human's approval
# in the app executes it (POST /api/tune/requests/{id}/approve, UI token). TUNE_NOT_REQUESTABLE stays human-only, without a
# request: the user plug-in toggle runs user code (T1).
TUNE_NEVER: frozenset[str] = frozenset({
    "tune_apply", "tune_export", "tune_flash", "tune_flash_start", "tune_flash_preflight", "tune_flash_abort",
    "tune_flash_backup", "tune_flash_dismiss", "tune_mark_stock", "tune_set_limits", "tune_delete_image",
    "tune_user_plugins", "tune_set_role", "tune_approve_request", "tune_reject_request",
})
TUNE_REQUEST_KINDS: tuple[str, ...] = ("apply", "export", "mark_stock", "set_limits", "set_roles", "flash", "mapfind_save",
                                       "checksum_fix")  # = tune/requests.KINDS
TUNE_NOT_REQUESTABLE: frozenset[str] = frozenset({"plugins", "user_plugins", "delete_image", "backup", "abort", "dismiss"})
TUNE_HUMAN_ONLY_PATH = re.compile(r"^/api/tune/(apply|export/|flash/|limits|plugins|images/[^/]+(/stock)?$|"
                                  r"defs/[^/]+/roles|requests/[^/]+/(approve|reject))")
TUNE_NEVER_TEXT = ("Kaarten toepassen, exporteren, stock markeren, grenzen of rollen zetten en een motorcomputer schrijven "
                   "voert alleen een mens uit, in de app zelf. Een agent kan het vragen (tune_request_action); de mens keurt "
                   "goed of weigert. Eigen plug-ins aanzetten kan een agent niet eens vragen.")


# ---- v6 werkplaatstablet (docs/V6.md §3.1) ---------------------------------------------------------------------------
# An agent reads, scans, runs a preflight (never gets a run token), ASKS for a run (POST /api/v6/requests) and may stop a run.
# Starting a run, answering a step, clearing fault codes, approving requests, confirming learned recipes, applying or undoing a
# module replacement, workshop reports and changing displays are the human's: no tool with these names may exist and no tool
# route may target these paths. tests/v6_engine/test_v6e_agents.py pins both.
V6_NEVER: frozenset[str] = frozenset({
    "v6_run_start", "v6_start_run", "v6_answer", "v6_run_answer", "v6_clear_dtcs", "v6_dtc_clear",
    "v6_approve_request", "v6_reject_request", "v6_learn_confirm", "v6_confirm_recipe", "v6_replace_apply",
    "v6_replace_undo", "v6_display_save", "v6_display_delete", "v6_report_start", "v6_report_finish",
})
V6_HUMAN_ONLY_PATH = re.compile(r"^/api/v6/(runs|runs/[^/]+/answer|modules/[^/]+/dtcs/clear|requests/[^/]+/(approve|reject)|"
                                r"learn/(tap/(start|stop|mark)|drafts/[^/]+/confirm|recipes/[^/]+)|"
                                r"replace/plans/[^/]+/(apply|undo)|report/(start|[^/]+/finish)|displays/[^/]+)$")


# ---- v7 eigen auto, eigen risico (docs/V7.md) ---------------------------------------------------------------------------
# Since v7 the OWNER may code drive-critical modules, run owner recipes that write (0x2E) or unlock (0x27) them, and flash
# with his own method plug-in. Every one of those doors is the human's in the app (UI token): no tool with these names may
# exist and no tool route may target these paths. An agent can only make a proposal. tests/v7_policy/test_v7_agents.py pins it.
V7_NEVER: frozenset[str] = frozenset({
    "plan_critical_coding", "apply_critical_coding", "restore_critical_coding", "critical_coding_plan",
    "critical_coding_apply", "critical_coding_restore", "v7_critical_confirm", "v6_critical_confirm",
})
V7_HUMAN_ONLY_PATH = re.compile(r"^/api/(coding/critical(/.*)?|functions/align/apply|v7/owner(/.*)?|tune/checksums/(find|owner))$")
V7_NEVER_TEXT = ("Een rijkritische module coderen, een eigen recept dat daar schrijft of toegang vraagt, en flashen met je eigen "
                 "plug-in doet alleen een mens, in de app zelf, met een extra bevestiging. Een agent kan alleen een voorstel maken.")
