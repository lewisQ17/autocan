"""The workbench tree must not reuse class names that the older screens style as blocks (2026-12-19: the tree's
address column used `.ad`, which app.css styles as a bordered card, so every address showed up as a box)."""
import re
from pathlib import Path

WEB = Path(__file__).resolve().parents[2] / "autocan" / "web"


def _block_classes() -> set[str]:
    css = (WEB / "css" / "app.css").read_text(encoding="utf-8")
    out = set()
    for m in re.finditer(r"(?m)^\.([a-z][\w-]*)\s*\{([^}]*)\}", css):
        if "border" in m.group(2) or "padding" in m.group(2):
            out.add(m.group(1))
    return out


def test_tree_classes_do_not_clash_with_legacy_blocks():
    js = (WEB / "js" / "shell" / "tree.js").read_text(encoding="utf-8")
    used = {c for attr in re.findall(r'class="([^"$]*)"', js) for c in attr.split()}
    clash = used & _block_classes()
    assert not clash, f"tree.js uses legacy block classes: {sorted(clash)}"
    assert "b-ad" in used
