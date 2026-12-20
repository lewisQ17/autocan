"""AutoCAN script library: 50+ ready-made Dutch scripts with header metadata, a compatibility check against the car, install,
upload (.script/.zip) and export. See docs/V3.md "Script library". HTTP routes: autocan/script/routes.py."""
from .header import CATEGORIES, Header, Requirement, parse_header
from .catalog import Library, LibraryScript, marker_id, with_marker
from .compat import Compat, Context, Needs, analyze, check, check_text
from .manager import LibraryManager, context_from_session

__all__ = ["CATEGORIES", "Header", "Requirement", "parse_header", "Library", "LibraryScript", "marker_id", "with_marker",
           "Compat", "Context", "Needs", "analyze", "check", "check_text", "LibraryManager", "context_from_session"]
