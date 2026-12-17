"""When the station is no longer inside a song.

iHeart keeps the previous title up through the spot that follows it. The
row's elapsed time passing the listed duration is the break. A title that is
itself a commercial or a station ident is one too. Singing does not count:
a choir will trip a speech heuristic, and that must not cut a chart.
"""

from __future__ import annotations

import re
from typing import Any

_BREAK = re.compile(
    r"\b(commercial|advertisement|ad break|promo break|station id|sweeper)\b",
    re.IGNORECASE,
)
_FREE = re.compile(r"\bcommercial[-\s]*free\b", re.IGNORECASE)
_IDENT = frozenset({"wnoh", "thebreeze", "1053thebreeze", "1053"})


def is_break_title(title: str, artist: str = "") -> bool:
    """True when the history row is a spot or a station ident, not a song."""
    text = f"{title} {artist}".strip()
    if not text or _FREE.search(text):
        return False
    if _BREAK.search(text):
        compact = re.sub(r"[^a-z0-9]", "", title.lower())
        return len(compact) <= 28
    ident = re.sub(r"[^a-z0-9]", "", title.lower())
    return ident in _IDENT and not artist.strip()


def song_ended(track: dict[str, Any], *, grace: float = 8.0) -> bool:
    """True once the station clock is past the listed song, plus a short tail."""
    try:
        elapsed = float(track.get("elapsed") or 0.0)
        duration = float(track.get("duration") or 0.0)
    except (TypeError, ValueError):
        return False
    if duration > 2000:
        duration /= 1000.0
    if duration < 20 or duration > 600:
        return False
    return elapsed > duration + grace
