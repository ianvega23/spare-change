"""The merchant sanitizer: the only free text a snapshot may carry (docs/adr/0007).

Whatever the ledger holds goes in; what comes out is null or 1 to 40 characters from a small ASCII
set, so it cannot carry markup, template syntax, bidi tricks, invisible characters or emoji. The
schema re-checks the same pattern (MERCHANT_PATTERN), so a bug here still cannot reach the output.
Pure standard library; imports nothing from the money path.
"""
from __future__ import annotations

import re
import unicodedata

MAX_LENGTH = 40
MERCHANT_PATTERN = re.compile(r"[A-Za-z0-9 &'.,#*/+@()-]{1,40}")
_OUTSIDE = re.compile(r"[^A-Za-z0-9 &'.,#*/+@()-]")


def sanitize(value) -> str | None:
    """A safe merchant string, or None when nothing safe is left (or the input is not text)."""
    if type(value) is not str:
        return None
    text = unicodedata.normalize("NFKD", value)
    # control (Cc) and format (Cf: zero-width, bidi marks and overrides) characters are deleted, not
    # replaced, so "a​b" stays "ab" instead of splitting a word
    text = "".join(ch for ch in text if unicodedata.category(ch) not in ("Cc", "Cf"))
    text = text.encode("ascii", "ignore").decode("ascii")  # drops accents, emoji, everything non-ASCII
    text = _OUTSIDE.sub(" ", text)
    text = " ".join(text.split())[:MAX_LENGTH].rstrip()
    return text or None
