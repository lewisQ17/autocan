"""Small shared helpers for the knowledge base (number formatting with Dutch decimal comma)."""
from __future__ import annotations


def num_text(v: float | int, dec: int = 0, unit: str = "") -> str:
    """Format a number the Dutch way: decimal comma, no thousands separator, unit after a space."""
    if isinstance(v, bool):
        s = "ja" if v else "nee"
    elif dec <= 0:
        s = str(int(round(v)))
    else:
        s = f"{v:.{dec}f}".replace(".", ",")
    return f"{s} {unit}".rstrip() if unit else s


def hex_text(data: bytes) -> str:
    return data.hex(" ").upper() if data else "–"
