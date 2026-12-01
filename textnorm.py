"""Text normalization shared by the school-data builder, the bot and the game pages.

The browser implements the same steps in JavaScript. Both sides are checked against
games/shared/norm_cases.json, so change this function and that file together.
"""

from __future__ import annotations

import re
import unicodedata

_WHITESPACE = re.compile(r"\s+")


def norm(text: str) -> str:
    """Normalize a guess or alias for comparison.

    Steps: 台 -> 臺 and 恒 -> 恆, Unicode NFKD, drop combining marks (accents),
    lowercase, remove all whitespace. Whitespace goes last because NFKD can
    produce new spaces (for example from U+00A8). Lowercasing follows the mark
    removal so "İ" becomes "i" rather than "i" plus a combining dot.
    """
    decomposed = unicodedata.normalize("NFKD", text.replace("台", "臺").replace("恒", "恆"))
    unmarked = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return _WHITESPACE.sub("", unmarked.lower())
