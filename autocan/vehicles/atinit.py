"""The `init` text of a WiCAN profile (`ATSP6;ATST96;ATSH79B;ATFCSH79B;ATFCSD300000;ATFCSM1;`) and of an AutoCAN custom value.

Nothing in this text is ever sent to the adapter: AutoCAN addresses a module with its own request (request id + reply id) and sets
protocol, time-outs and flow control itself. Only two instructions are used, and only to fill in what the person left empty:
`ATSH<id>` (the request id = "module") and `ATCRA<id>` (the reply id = "antwoord-adres"). Everything else is kept as written and
reported back as "niet gebruikt". Text that is not a list of AT instructions is refused, so this field can never carry a request.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .addressing import AddressError

MAX_LEN = 200
_AT = re.compile(r"^AT[A-Z]{1,4}[0-9A-F?]*$")


@dataclass(slots=True)
class AtInit:
    header: str | None = None
    rax: str | None = None
    unused: list[str] = field(default_factory=list)       # instructions kept but not used, as written (uppercase)


def parse_at_init(text: object) -> AtInit:
    """Raises AddressError (Dutch) when the text is not a list of AT instructions."""
    out = AtInit()
    if text is None or text == "":
        return out
    if not isinstance(text, str) or len(text) > MAX_LEN:
        raise AddressError(f"De start-instelling (init) moet tekst zijn van hoogstens {MAX_LEN} tekens.")
    for raw in re.split(r"[;\n\r]+", text):
        tok = raw.strip().upper()
        if not tok:
            continue
        compact = tok.replace(" ", "")
        m = _AT.match(compact)
        if not m:
            raise AddressError(f"'{raw.strip()[:30]}' is geen AT-instelling. In dit veld staan alleen instellingen zoals ATSH7E0 of ATCRA7E8, "
                               "gescheiden door puntkomma's. Een vraag aan de auto hoort in het veld 'Vraag'.")
        # the argument of ATSH / ATCRA is hex, so its first letter may be A-F: split by prefix, not by the regex groups
        if compact.startswith("ATCRA") and compact[5:] and re.fullmatch(r"[0-9A-F]+", compact[5:]):
            out.rax = compact[5:]
        elif compact.startswith("ATSH") and compact[4:] and re.fullmatch(r"[0-9A-F]+", compact[4:]):
            out.header = compact[4:]
        else:
            out.unused.append(compact)
    return out
